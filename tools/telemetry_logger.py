#!/usr/bin/env python3
"""Read-only 24/7 telemetry logger for NVIDIA DGX Spark (GB10) long-running soak benchmarks.

Logs one compact JSONL line per interval into daily rotating files:
  <out-dir>/telemetry-YYYY-MM-DD.jsonl

Captures all 7 ACPI thermal zones separately (TSOC, CPU clusters TS0E/TS0P/TS1E/TS1P,
TGPU, TUNC), nvidia-smi GPU die temp/util/MHz/power, NVMe and ConnectX (mlx5) hwmon temps,
ACPI fan RPMs, SparkBreeze /run/spark-fan/status.json health counters, memory headroom,
and optional local vLLM /metrics request concurrency.

Strictly read-only; never writes to sysfs, clocks, fans, or inference APIs.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import signal
import subprocess
import time
import urllib.request
from pathlib import Path

ZONE_NAMES = {
    0: "tsoc_c",
    1: "ts0e_c",
    2: "ts0p_c",
    3: "ts1e_c",
    4: "ts1p_c",
    5: "tgpu_c",
    6: "tunc_c",
}


def read_acpi_zones() -> dict[str, float]:
    zones: dict[str, float] = {}
    for idx, key in ZONE_NAMES.items():
        p = Path(f"/sys/class/thermal/thermal_zone{idx}/temp")
        try:
            zones[key] = round(int(p.read_text().strip()) / 1000.0, 2)
        except (OSError, ValueError):
            continue
    cpu_vals = [zones[k] for k in ("ts0e_c", "ts0p_c", "ts1e_c", "ts1p_c") if k in zones]
    if cpu_vals:
        zones["cpu_max_c"] = max(cpu_vals)
    if zones:
        zones["acpitz_max_c"] = max(zones[k] for k in ZONE_NAMES.values() if k in zones)
    return zones


def read_hwmon() -> tuple[list[int], float | None, float | None]:
    fans: list[int] = []
    nvme_vals: list[float] = []
    mlx5_vals: list[float] = []
    for hw in sorted(Path("/sys/class/hwmon").glob("hwmon*")):
        for fp in sorted(hw.glob("fan*_input")):
            try:
                fans.append(int(fp.read_text().strip()))
            except (OSError, ValueError):
                pass
        try:
            name = (hw / "name").read_text().strip()
        except OSError:
            continue
        if name in ("nvme", "mlx5"):
            for tp in sorted(hw.glob("temp*_input")):
                try:
                    val = round(int(tp.read_text().strip()) / 1000.0, 2)
                    if name == "nvme":
                        nvme_vals.append(val)
                    else:
                        mlx5_vals.append(val)
                except (OSError, ValueError):
                    pass
    return (
        fans,
        max(nvme_vals) if nvme_vals else None,
        max(mlx5_vals) if mlx5_vals else None,
    )


def read_gpu() -> dict[str, float | int | None]:
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=temperature.gpu,utilization.gpu,clocks.gr,power.draw",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=4,
        ).strip()
        t, u, m, w = [x.strip() for x in out.splitlines()[0].split(",")]
        return {
            "gpu_c": int(float(t)),
            "gpu_util": int(float(u)),
            "gpu_mhz": int(float(m)),
            "gpu_w": round(float(w), 2),
        }
    except Exception:
        return {"gpu_c": None, "gpu_util": None, "gpu_mhz": None, "gpu_w": None}


def read_memory() -> tuple[float | None, float | None]:
    avail_kb = swap_tot = swap_free = None
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                avail_kb = int(line.split()[1])
            elif line.startswith("SwapTotal:"):
                swap_tot = int(line.split()[1])
            elif line.startswith("SwapFree:"):
                swap_free = int(line.split()[1])
    except OSError:
        return None, None
    avail_gib = round(avail_kb / 1048576.0, 2) if avail_kb is not None else None
    swap_used_mib = (
        round((swap_tot - swap_free) / 1024.0, 1)
        if (swap_tot is not None and swap_free is not None)
        else None
    )
    return avail_gib, swap_used_mib


def read_spark_fan() -> dict[str, object]:
    p = Path("/run/spark-fan/status.json")
    try:
        d = json.loads(p.read_text())
        return {
            "fan_level": d.get("level"),
            "fan_duty": d.get("duty_percent"),
            "fan_feed": d.get("feed_deci_c"),
            "fan_err": d.get("last_error"),
            "fan_restore_err": d.get("restore_error"),
            "fan_retries": d.get("rpc_busy_retries"),
        }
    except Exception:
        return {}


def read_vllm_metrics(url: str) -> dict[str, int | None]:
    try:
        with urllib.request.urlopen(url, timeout=2.0) as resp:
            text = resp.read().decode("utf-8", "replace")
        m_run = re.findall(r"^vllm:num_requests_running(?:\{[^}]*\})?\s+([0-9.eE+-]+)", text, re.M)
        m_wait = re.findall(r"^vllm:num_requests_waiting(?:\{[^}]*\})?\s+([0-9.eE+-]+)", text, re.M)
        return {
            "vllm_running": int(sum(float(x) for x in m_run)) if m_run else 0,
            "vllm_waiting": int(sum(float(x) for x in m_wait)) if m_wait else 0,
        }
    except Exception:
        return {"vllm_running": None, "vllm_waiting": None}


def collect_sample(vllm_metrics_url: str | None) -> dict[str, object]:
    now = time.time()
    fans, nvme_c, mlx5_c = read_hwmon()
    mem_gib, swap_mib = read_memory()
    row: dict[str, object] = {
        "ts": round(now, 2),
        "utc": datetime.datetime.fromtimestamp(now, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "host": os.uname().nodename,
        **read_acpi_zones(),
        **read_gpu(),
        "nvme_c": nvme_c,
        "mlx5_c": mlx5_c,
        "acpi_rpm": fans,
        "mem_avail_gib": mem_gib,
        "swap_used_mib": swap_mib,
        **read_spark_fan(),
    }
    if vllm_metrics_url:
        row.update(read_vllm_metrics(vllm_metrics_url))
    return row


def main() -> int:
    ap = argparse.ArgumentParser(description="SparkBreeze read-only 24/7 telemetry logger")
    ap.add_argument("--out-dir", type=Path, default=Path.home() / "sparkbreeze-telemetry")
    ap.add_argument("--interval-s", type=float, default=10.0)
    ap.add_argument("--vllm-metrics-url", type=str, default=None)
    ap.add_argument("--once", action="store_true", help="Emit one sample to stdout and exit")
    args = ap.parse_args()

    if args.once:
        print(json.dumps(collect_sample(args.vllm_metrics_url), sort_keys=True))
        return 0

    args.out_dir.mkdir(parents=True, exist_ok=True)
    stop = False

    def handle(_sig: int, _frame: object) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, handle)
    signal.signal(signal.SIGINT, handle)

    while not stop:
        t0 = time.monotonic()
        row = collect_sample(args.vllm_metrics_url)
        day = str(row["utc"])[:10]
        out_path = args.out_dir / f"telemetry-{day}.jsonl"
        with out_path.open("a") as fh:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
        deadline = t0 + args.interval_s
        while not stop and time.monotonic() < deadline:
            time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
