#!/usr/bin/env python3
"""Summarize SparkBreeze telemetry_logger.py JSONL logs into anonymized Markdown/JSON stats.

Usage:
  python3 tools/summarize_soak.py /path/to/node1 /path/to/node2 [/path/to/node3 ...]
  python3 tools/summarize_soak.py --json /path/to/node1 ...
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path


def percentile(values: list[float], pct: float) -> float:
    s = sorted(values)
    idx = int(round((pct / 100.0) * (len(s) - 1)))
    return s[max(0, min(len(s) - 1, idx))]


def load_dir(path: Path) -> list[dict]:
    files = sorted(path.glob("telemetry-*.jsonl")) if path.is_dir() else [path]
    rows: list[dict] = []
    for f in files:
        with f.open() as fh:
            for line in fh:
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
    rows.sort(key=lambda r: r.get("ts", 0.0))
    return rows


def summarize_node(label: str, rows: list[dict], load_util: int, load_watts: float) -> dict:
    if not rows:
        return {"node": label, "samples": 0}
    span_h = (rows[-1]["ts"] - rows[0]["ts"]) / 3600.0 if len(rows) > 1 else 0.0
    loaded = [
        r for r in rows
        if (r.get("gpu_util") or 0) >= load_util or (r.get("gpu_w") or 0.0) >= load_watts
    ]
    src = loaded or rows

    def stats(key: str) -> dict | None:
        vals = [float(r[key]) for r in src if r.get(key) is not None]
        if not vals:
            return None
        return {
            "med": round(statistics.median(vals), 1),
            "p95": round(percentile(vals, 95), 1),
            "max": round(max(vals), 1),
        }

    rpms = [max(r["acpi_rpm"]) for r in src if r.get("acpi_rpm")]
    mem = [float(r["mem_avail_gib"]) for r in rows if r.get("mem_avail_gib") is not None]
    swap = [float(r["swap_used_mib"]) for r in rows if r.get("swap_used_mib") is not None]
    levels = [int(r["fan_level"]) for r in src if r.get("fan_level") is not None]

    return {
        "node": label,
        "total_samples": len(rows),
        "span_hours": round(span_h, 2),
        "loaded_samples": len(loaded),
        "loaded_minutes": round(len(loaded) * 10.0 / 60.0, 1),
        "cpu_clusters_c": stats("cpu_max_c"),
        "tsoc_c": stats("tsoc_c"),
        "gpu_c": stats("gpu_c"),
        "tgpu_c": stats("tgpu_c"),
        "nvme_c": stats("nvme_c"),
        "mlx5_c": stats("mlx5_c"),
        "gpu_w": stats("gpu_w"),
        "rpm": {
            "med": round(statistics.median(rpms)),
            "p95": round(percentile([float(x) for x in rpms], 95)),
            "max": max(rpms),
        } if rpms else None,
        "max_level": max(levels) if levels else None,
        "min_mem_gib": round(min(mem), 2) if mem else None,
        "max_swap_mib": round(max(swap), 1) if swap else None,
        "max_fan_err": max((int(r.get("fan_err") or 0) for r in rows), default=0),
        "max_restore_err": max((int(r.get("fan_restore_err") or 0) for r in rows), default=0),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Summarize SparkBreeze JSONL soak telemetry")
    ap.add_argument("paths", nargs="+", type=Path, help="Per-node telemetry directories or JSONL files")
    ap.add_argument("--load-util", type=int, default=30, help="GPU util %% threshold for active load")
    ap.add_argument("--load-watts", type=float, default=18.0, help="GPU power W threshold for active load")
    ap.add_argument("--json", action="store_true", help="Output raw JSON")
    args = ap.parse_args()

    out = []
    for idx, p in enumerate(args.paths, start=1):
        out.append(summarize_node(f"Node {idx}", load_dir(p), args.load_util, args.load_watts))

    if args.json:
        print(json.dumps(out, indent=2))
        return 0

    print("| Node | Span (h) | Loaded (m) | CPU Clusters med/p95/max | TSOC med/p95/max | GPU med/p95/max | Fan RPM med/max | Power med/max | EC Errors |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for r in out:
        if r.get("total_samples", 0) == 0:
            continue
        c = r["cpu_clusters_c"]
        t = r["tsoc_c"]
        g = r["gpu_c"]
        f = r["rpm"]
        w = r["gpu_w"]
        print(
            f"| **{r['node']}** | {r['span_hours']:.1f} | {r['loaded_minutes']:.1f} | "
            f"{c['med']}/{c['p95']}/{c['max']} C | {t['med']}/{t['p95']}/{t['max']} C | "
            f"{g['med']}/{g['p95']}/{g['max']} C | {f['med']:,}/{f['max']:,} | "
            f"{w['med']}/{w['max']} W | {r['max_fan_err']} |"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
