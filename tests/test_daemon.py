"""Unit tests for spark_fan_daemon.py (5-step gradual curve) and static safety checks."""

from __future__ import annotations

import ast
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "daemon"))

import spark_fan_daemon as d  # noqa: E402


def test_five_step_escalation():
    c = d.FloorCurve()
    # Cool idle < 50 C -> stock (0, zero bus writes)
    assert c.update(47.0, {"nvme": 40.0, "mlx5": 50.0}, now=0.0) == 0
    assert c.level == 0
    # Warm idle >= 50 C -> 830 (40%, ~2,800 RPM)
    assert c.update(50.0, {"nvme": 40.0, "mlx5": 50.0}, now=2.0) == 830
    assert c.level == 1
    # 24/7 sustained cruise >= 58 C -> 910 (54%, ~3,500 RPM)
    assert c.update(58.0, {"nvme": 45.0, "mlx5": 55.0}, now=4.0) == 910
    assert c.level == 2
    # Heavy burst >= 72 C -> 970 (75%, ~4,335 RPM)
    assert c.update(72.0, {"nvme": 45.0, "mlx5": 55.0}, now=6.0) == 970
    assert c.level == 3
    # Emergency >= 80 C -> 1010 (100%)
    assert c.update(80.0, {"nvme": 45.0, "mlx5": 55.0}, now=8.0) == 1010
    assert c.level == 4


def test_step_down_hysteresis_60s_4c():
    c = d.FloorCurve()
    assert c.update(81.0, {}, now=0.0) == 1010
    assert c.level == 4
    # At 77 C (within 4 C hysteresis band of 80 C), must NOT step down
    assert c.update(77.0, {}, now=10.0) == 1010
    assert c.update(77.0, {}, now=120.0) == 1010
    assert c.level == 4
    # Drop to 75 C (<= 80 - 4 = 76 C), starts 60 s hold timer
    assert c.update(75.0, {}, now=130.0) == 1010
    assert c.update(75.0, {}, now=189.0) == 1010
    assert c.level == 4
    # After 60 s hold, drops cleanly to level 3 (970)
    assert c.update(75.0, {}, now=190.0) == 970
    assert c.level == 3
    # Drop to 45 C (below all thresholds - 4 C), holds 60 s then returns to stock (0)
    assert c.update(45.0, {}, now=200.0) == 970
    assert c.update(45.0, {}, now=259.0) == 970
    assert c.update(45.0, {}, now=260.0) == 0
    assert c.level == 0


def test_never_cooler_than_reality_invariant():
    c = d.FloorCurve()
    # Below 50 C returns 0 (stock EC physical sensors); >= 50 C always >= real temp
    assert c.update(48.5, {}, now=0.0) == 0
    for temp in (50.0, 58.0, 72.0, 80.0, 91.5, 97.2, 101.4, 105.0):
        feed = c.update(temp, {}, now=0.0)
        assert feed >= math.ceil(temp * 10.0), f"fed {feed} < real {temp}"


def test_component_nvme_and_mlx5_escalation():
    c = d.FloorCurve()
    assert c.update(45.0, {"nvme": 58.0, "mlx5": 50.0}, now=0.0) == 830
    assert c.level == 1
    assert c.update(45.0, {"nvme": 65.0, "mlx5": 50.0}, now=2.0) == 910
    assert c.level == 2
    assert c.update(45.0, {"nvme": 50.0, "mlx5": 88.0}, now=4.0) == 970
    assert c.level == 3
    assert c.update(45.0, {"nvme": 78.0, "mlx5": 50.0}, now=6.0) == 1010
    assert c.level == 4


def test_parse_driver_status():
    sample = (
        "serial=ABC123 owner=nvidia-ffa-ec owner_error=0 read_only=1 auto_renew=1 "
        "lease_sec=10 active=0 changed=0 policy_c=0 policy_deci_c=0 rpm=2255,2313 "
        "baseline_rpm=2255,2313 tach_error=0 idle_error=0 native_error=0 native=65535,65535 "
        "duty_error=0 duty_percent=30,30 mailbox=0x8 sent=0 skipped=0 last_error=0 "
        "restore_error=0 lease_ms=0"
    )
    st = d.parse_driver_status(sample)
    assert st["owner"] == "nvidia-ffa-ec"
    assert st["read_only"] == 1
    assert st["rpm"] == [2255, 2313]
    assert st["duty_percent"] == [30, 30]
    assert st["native"] == [65535, 65535]


def test_zero_clock_or_acpi_fan_writes_in_package():
    forbidden = (
        "scaling_max_freq",
        "scaling_min_freq",
        "scaling_governor",
        "-lgc",
        "-rgc",
        "cooling_device",
        "cur_state",
    )
    for rel in (
        "kernel/dgx_spark_fan.c",
        "systemd/spark-fan-module.service",
        "systemd/spark-fan.service",
    ):
        text = (ROOT / rel).read_text()
        for token in forbidden:
            assert token not in text, f"Forbidden token {token!r} found in {rel}"
    for rel in ("daemon/spark_fan_daemon.py", "daemon/load_driver.py"):
        tree = ast.parse((ROOT / rel).read_text(), filename=rel)
        docstrings = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if (
                    node.body
                    and isinstance(node.body[0], ast.Expr)
                    and isinstance(node.body[0].value, ast.Constant)
                    and isinstance(node.body[0].value.value, str)
                ):
                    docstrings.add(id(node.body[0].value))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
                for token in forbidden:
                    assert token not in node.value, f"Forbidden token {token!r} in {rel}"
            elif isinstance(node, ast.Name):
                for token in forbidden:
                    assert token not in node.id, f"Forbidden token {token!r} in {rel}"


def test_fault_preserves_full_speed_and_delays_ready():
    import tempfile
    from unittest import mock

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        sysfs = root / "sysfs"
        sysfs.mkdir()
        (sysfs / "status").write_text(
            "serial=X owner=nvidia-ffa-ec owner_error=0 read_only=0 active=0 changed=0 "
            "policy_deci_c=0 rpm=2250,2300 duty_percent=30,30 lease_ms=0 last_error=0 restore_error=0\n"
        )
        writes: list[str] = []
        policy = sysfs / "policy_deci_c"
        policy.write_text("0\n")
        orig_write = Path.write_text

        def spy_write(self: Path, data: str, *a, **kw):
            if self == policy:
                writes.append(data.strip())
            return orig_write(self, data, *a, **kw)

        notifies: list[str] = []
        with (
            mock.patch.object(d, "verify_platform"),
            mock.patch.object(d, "check_conflicts"),
            mock.patch.object(d, "discover_thermal_zones", return_value=[]),
            mock.patch.object(d, "discover_components", return_value={}),
            mock.patch.object(d, "collect_sample", side_effect=RuntimeError("sensor gone")),
            mock.patch.object(d, "sd_notify", side_effect=notifies.append),
            mock.patch.object(Path, "write_text", spy_write),
        ):
            rc = d.run_daemon(sysfs, root / "status.json", poll_s=0.1)
        assert rc == 1
        assert notifies == [], f"READY must not be sent before first healthy sample: {notifies}"
        assert writes == ["1010"], f"Fault must hold 1010 without clearing to 0: {writes}"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"PASS {name}")
