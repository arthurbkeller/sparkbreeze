#!/usr/bin/env python3
"""Minimal fan-only EC 3.13.7 policy daemon for NVIDIA DGX Spark (kernel 7.0.0-1025+).

Drives /sys/devices/faux/dgx_spark_fan/policy_deci_c.
Never modifies CPU frequency limits, GPU clock locks, or ACPI fan cooling states.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

EC_GUID = "3d13c989-e6a8-4ead-95ee-921f09868f65"
SOC_GUID = "b488217b-3895-4fc0-b1bf-ab7005a2d45a"
EC_VERSION_3_13_7 = 0x03000D07
SOC_VERSION_2_158_15 = 0x02009E0F
EXPECTED_BIOS = "5.36_0ACUM028"

SYSFS_DIR = Path("/sys/devices/faux/dgx_spark_fan")
STATUS_OUT = Path("/run/spark-fan/status.json")

# EC 3.13.7 Profile A 5-step gradual 24/7 longevity curve (measured on our P4242 Sparks):
#   Level 0 (< 50 C):      0 (stock 30% duty, ~2,120-2,300 RPM; zero bus writes)
#   Level 1 (>= 50 C):   830 (40% duty, ~2,800 RPM; gentle warm-idle pre-cooling)
#   Level 2 (>= 58 C):   910 (54% duty, ~3,450-3,610 RPM; 24/7 sustained load cruise)
#   Level 3 (>= 72 C):   970 (75% duty, ~4,210-4,460 RPM; heavy burst headroom)
#   Level 4 (>= 80 C):  1010 (100% duty, max; emergency thermal ceiling)
STEPS: tuple[tuple[float, int], ...] = (
    (-999.0, 0),
    (50.0, 830),
    (58.0, 910),
    (72.0, 970),
    (80.0, 1010),
)

# Secondary component escalation thresholds (C) mapped to levels 1, 2, 3, 4.
COMPONENT_THRESHOLDS: dict[str, tuple[float, float, float, float]] = {
    "nvme": (58.0, 65.0, 72.0, 78.0),
    "mlx5": (70.0, 80.0, 88.0, 95.0),
}

HYSTERESIS_C = 4.0
STEP_DOWN_HOLD_S = 60.0
POLL_INTERVAL_S = 2.0
GPU_GRACE_S = 20.0

CONFLICTING_UNITS = (
    "spark-chill-fan.service",
    "spark-chill-throttle.service",
    "spark-chill-module.service",
    "nvfancontrol.service",
    "dgx-fan-control.service",
    "sparkfan.service",
)


@dataclass
class Sample:
    zones_c: dict[str, float]
    gpu_c: float | None
    components_c: dict[str, float | None]
    hottest_c: float


class FloorCurve:
    """Five-level gradual 24/7 curve with immediate step-up and damped step-down."""

    def __init__(
        self,
        steps: tuple[tuple[float, int], ...] = STEPS,
        hysteresis_c: float = HYSTERESIS_C,
        hold_s: float = STEP_DOWN_HOLD_S,
    ) -> None:
        self.steps = steps
        self.hysteresis_c = hysteresis_c
        self.hold_s = hold_s
        self.level = 0
        self.down_since: float | None = None

    def desired_level(self, hottest_c: float, components_c: dict[str, float | None]) -> int:
        lvl = 0
        for idx, (thresh, _) in enumerate(self.steps):
            if hottest_c >= thresh:
                lvl = idx
        for name, thresholds in COMPONENT_THRESHOLDS.items():
            val = components_c.get(name)
            if val is None:
                continue
            for offset, thresh in enumerate(thresholds, start=1):
                if val >= thresh:
                    lvl = max(lvl, offset)
        return lvl

    def update(self, hottest_c: float, components_c: dict[str, float | None], now: float) -> int:
        want = self.desired_level(hottest_c, components_c)
        if want > self.level:
            self.level = want
            self.down_since = None
        elif want < self.level:
            if self._below_hysteresis(self.level, hottest_c, components_c):
                if self.down_since is None:
                    self.down_since = now
                elif now - self.down_since >= self.hold_s:
                    # Step down to the highest level still justified after hysteresis.
                    self.level = want
                    self.down_since = None
            else:
                self.down_since = None
        else:
            self.down_since = None

        step_deci_c = self.steps[self.level][1]
        if step_deci_c == 0:
            return 0
        # Hard safety invariant: whenever overriding EC input, never feed cooler than reality.
        real_deci_c = int(math.ceil(hottest_c * 10.0))
        return max(step_deci_c, real_deci_c)

    def _below_hysteresis(
        self, level: int, hottest_c: float, components_c: dict[str, float | None]
    ) -> bool:
        if level <= 0:
            return True
        if hottest_c > self.steps[level][0] - self.hysteresis_c:
            return False
        for name, thresholds in COMPONENT_THRESHOLDS.items():
            val = components_c.get(name)
            if val is not None and val > thresholds[level - 1] - self.hysteresis_c:
                return False
        return True


def sd_notify(msg: str) -> None:
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return
    if addr.startswith("@"):
        addr = "\0" + addr[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.sendto(msg.encode("ascii"), addr)
    except OSError:
        pass


def verify_platform(
    dmi_root: Path = Path("/sys/class/dmi/id"),
    esrt_root: Path = Path("/sys/firmware/efi/esrt/entries"),
) -> None:
    checks = {
        "sys_vendor": "NVIDIA",
        "product_name": "NVIDIA_DGX_Spark",
        "board_name": "P4242",
        "bios_version": EXPECTED_BIOS,
    }
    for name, expected in checks.items():
        actual = (dmi_root / name).read_text().strip()
        if actual != expected:
            raise RuntimeError(f"Platform mismatch on {name}: got {actual!r}, expected {expected!r}")

    fw: dict[str, int] = {}
    if esrt_root.exists():
        for entry in esrt_root.glob("*"):
            guid_file = entry / "fw_class"
            ver_file = entry / "fw_version"
            if guid_file.exists() and ver_file.exists():
                fw[guid_file.read_text().strip().lower()] = int(ver_file.read_text().strip(), 0)
    if fw:
        if fw.get(EC_GUID) != EC_VERSION_3_13_7:
            raise RuntimeError(f"EC firmware mismatch: {fw.get(EC_GUID)}")
        if fw.get(SOC_GUID) != SOC_VERSION_2_158_15:
            raise RuntimeError(f"SoC firmware mismatch: {fw.get(SOC_GUID)}")


def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("NOTIFY_SOCKET", None)
    return env


def check_conflicts() -> None:
    for unit in CONFLICTING_UNITS:
        r = subprocess.run(
            ["systemctl", "is-active", "--quiet", unit],
            capture_output=True,
            timeout=5,
            env=_clean_env(),
        )
        if r.returncode == 0:
            raise RuntimeError(f"Conflicting fan service active: {unit}")


def parse_driver_status(text: str) -> dict[str, object]:
    out: dict[str, object] = {}
    for tok in text.split():
        if "=" not in tok:
            continue
        k, v = tok.split("=", 1)
        if k in ("serial", "owner"):
            out[k] = v
        elif k in ("rpm", "duty_percent", "baseline_rpm", "native"):
            out[k] = [int(x) for x in v.split(",")]
        else:
            try:
                out[k] = int(v, 0)
            except ValueError:
                out[k] = v
    return out


def discover_thermal_zones(root: Path = Path("/sys/class/thermal")) -> list[Path]:
    zones = sorted(root.glob("thermal_zone*/temp"))
    if not zones:
        raise RuntimeError("No ACPI thermal zones found")
    return zones


def discover_components(root: Path = Path("/sys/class/hwmon")) -> dict[str, list[Path]]:
    found: dict[str, list[Path]] = {k: [] for k in COMPONENT_THRESHOLDS}
    for hw in sorted(root.glob("hwmon*")):
        name_p = hw / "name"
        temp_p = hw / "temp1_input"
        try:
            name = name_p.read_text().strip()
        except OSError:
            continue
        if name in found and temp_p.exists():
            found[name].append(temp_p)
    return found


def read_gpu_temp() -> float:
    r = subprocess.run(
        ["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
        capture_output=True,
        text=True,
        timeout=4,
        env=_clean_env(),
    )
    if r.returncode != 0:
        raise RuntimeError(f"nvidia-smi failed: {r.stderr.strip()}")
    val = float(r.stdout.strip().splitlines()[0])
    if not math.isfinite(val) or not (-10.0 <= val <= 130.0):
        raise RuntimeError(f"Invalid GPU temperature: {val}")
    return val


def collect_sample(
    zone_paths: list[Path],
    comp_paths: dict[str, list[Path]],
    allow_gpu_miss: bool,
) -> tuple[Sample, bool]:
    zones: dict[str, float] = {}
    for p in zone_paths:
        val = int(p.read_text().strip()) / 1000.0
        if not math.isfinite(val) or not (-10.0 <= val <= 130.0):
            raise RuntimeError(f"Invalid zone temp at {p}: {val}")
        zones[p.parent.name] = val

    gpu_ok = True
    gpu_c: float | None = None
    try:
        gpu_c = read_gpu_temp()
    except Exception:
        gpu_ok = False
        if not allow_gpu_miss:
            raise

    comps: dict[str, float | None] = {}
    for name, paths in comp_paths.items():
        vals: list[float] = []
        for p in paths:
            try:
                v = int(p.read_text().strip()) / 1000.0
                if math.isfinite(v) and -10.0 <= v <= 130.0:
                    vals.append(v)
            except (OSError, ValueError):
                continue
        comps[name] = max(vals) if vals else None

    hottest = max(zones.values())
    if gpu_c is not None:
        hottest = max(hottest, gpu_c)
    return Sample(zones_c=zones, gpu_c=gpu_c, components_c=comps, hottest_c=hottest), gpu_ok


def write_status_atomic(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".status.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(payload, fh, sort_keys=True)
            fh.write("\n")
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def run_daemon(sysfs_dir: Path, status_out: Path, poll_s: float) -> int:
    verify_platform()
    check_conflicts()

    status_path = sysfs_dir / "status"
    policy_path = sysfs_dir / "policy_deci_c"
    if not status_path.exists() or not policy_path.exists():
        raise RuntimeError(f"Driver sysfs interface missing under {sysfs_dir}")

    init_st = parse_driver_status(status_path.read_text())
    if init_st.get("read_only"):
        raise RuntimeError("Driver loaded in read_only=1 mode; refusing to run active daemon")

    zones = discover_thermal_zones()
    comps = discover_components()
    curve = FloorCurve()
    stop = False

    def handle_signal(signum: int, _frame: object) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    last_gpu_ok = time.monotonic()
    last_level = -1
    override_active = bool(init_st.get("active") or init_st.get("changed"))
    ready_sent = False
    faulted = False

    try:
        while not stop:
            now = time.monotonic()
            allow_miss = (now - last_gpu_ok) < GPU_GRACE_S
            try:
                sample, gpu_ok = collect_sample(zones, comps, allow_gpu_miss=allow_miss)
                if gpu_ok:
                    last_gpu_ok = now
                feed = curve.update(sample.hottest_c, sample.components_c, now)
            except Exception as exc:
                faulted = True
                # Fail-safe: hold full cooling for the remaining kernel lease while systemd restarts us.
                try:
                    policy_path.write_text("1010\n")
                except OSError:
                    pass
                print(f"spark-fan fault: {exc}", file=sys.stderr, flush=True)
                return 1

            if stop:
                break

            if feed > 0:
                policy_path.write_text(f"{feed}\n")
                override_active = True
            elif override_active:
                policy_path.write_text("0\n")
                override_active = False

            drv = parse_driver_status(status_path.read_text())
            if curve.level != last_level:
                print(
                    f"spark-fan step level={curve.level} feed={feed} hottest={sample.hottest_c:.1f}C "
                    f"gpu={sample.gpu_c}C comps={sample.components_c} rpm={drv.get('rpm')} "
                    f"duty={drv.get('duty_percent')}",
                    flush=True,
                )
                last_level = curve.level

            write_status_atomic(
                status_out,
                {
                    "ts": round(time.time(), 3),
                    "level": curve.level,
                    "feed_deci_c": feed,
                    "hottest_c": round(sample.hottest_c, 2),
                    "gpu_c": sample.gpu_c,
                    "components_c": sample.components_c,
                    "rpm": drv.get("rpm"),
                    "duty_percent": drv.get("duty_percent"),
                    "lease_ms": drv.get("lease_ms"),
                    "owner": drv.get("owner"),
                    "owner_error": drv.get("owner_error"),
                    "tach_error": drv.get("tach_error"),
                    "idle_error": drv.get("idle_error"),
                    "native_error": drv.get("native_error"),
                    "duty_error": drv.get("duty_error"),
                    "last_error": drv.get("last_error"),
                    "restore_error": drv.get("restore_error"),
                    "rpc_busy_retries": drv.get("rpc_busy_retries"),
                    "send_retries": drv.get("send_retries"),
                },
            )
            if not ready_sent:
                sd_notify("READY=1")
                ready_sent = True
            sd_notify("WATCHDOG=1")
            sleep_end = time.monotonic() + poll_s
            while not stop and time.monotonic() < sleep_end:
                time.sleep(min(0.25, max(0.0, sleep_end - time.monotonic())))
    finally:
        if not faulted:
            try:
                policy_path.write_text("0\n")
                drv = parse_driver_status(status_path.read_text())
                print(
                    f"spark-fan stopped cleanly: active={drv.get('active')} "
                    f"changed={drv.get('changed')} restore_error={drv.get('restore_error')}",
                    flush=True,
                )
            except Exception as exc:
                print(f"spark-fan release warning: {exc}", file=sys.stderr, flush=True)

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="DGX Spark EC 3.13.7 gradual 5-step fan daemon")
    parser.add_argument("--sysfs-dir", type=Path, default=SYSFS_DIR)
    parser.add_argument("--status-out", type=Path, default=STATUS_OUT)
    parser.add_argument("--poll-s", type=float, default=POLL_INTERVAL_S)
    args = parser.parse_args()
    return run_daemon(args.sysfs_dir, args.status_out, args.poll_s)


if __name__ == "__main__":
    raise SystemExit(main())
