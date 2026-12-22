#!/usr/bin/env python3
"""Safe loader for dgx_spark_fan on kernel 7.0.0-1025+.

Never writes to ACPI fan cooling controls or CPU/GPU clock controls.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

EC_GUID = "3d13c989-e6a8-4ead-95ee-921f09868f65"
SOC_GUID = "b488217b-3895-4fc0-b1bf-ab7005a2d45a"
EC_VERSION_3_13_7 = 0x03000D07
SOC_VERSION_2_158_15 = 0x02009E0F
EXPECTED_BIOS = "5.36_0ACUM028"
OEM_UUID = "884a63a0-3285-4120-83aa-eec008a0a546"
SYSFS_STATUS = Path("/sys/devices/faux/dgx_spark_fan/status")


def read_dmi() -> dict[str, str]:
    root = Path("/sys/class/dmi/id")
    fields = ("sys_vendor", "product_name", "board_name", "bios_version", "product_serial", "product_uuid")
    return {f: (root / f).read_text().strip() for f in fields}


def verify_esrt() -> None:
    root = Path("/sys/firmware/efi/esrt/entries")
    fw: dict[str, int] = {}
    for entry in root.glob("*"):
        g = entry / "fw_class"
        v = entry / "fw_version"
        if g.exists() and v.exists():
            fw[g.read_text().strip().lower()] = int(v.read_text().strip(), 0)
    if fw.get(EC_GUID) != EC_VERSION_3_13_7:
        raise RuntimeError(f"Expected EC 3.13.7 (0x{EC_VERSION_3_13_7:08x}), found {fw.get(EC_GUID)}")
    if fw.get(SOC_GUID) != SOC_VERSION_2_158_15:
        raise RuntimeError(f"Expected SoC 2.158.15 (0x{SOC_VERSION_2_158_15:08x}), found {fw.get(SOC_GUID)}")


def verify_ffa_owner(wait_s: float = 5.0) -> str:
    deadline = time.monotonic() + wait_s
    while True:
        matches = []
        for dev in sorted(Path("/sys/bus/arm_ffa/devices").glob("arm-ffa-*")):
            u = (dev / "uuid").read_text().strip().lower()
            if u == OEM_UUID:
                drv = dev / "driver"
                owner = drv.resolve().name if drv.is_symlink() else "(none)"
                matches.append((dev.name, owner))
        if len(matches) == 1:
            name, owner = matches[0]
            if owner not in ("(none)", "nvidia-ffa-ec"):
                raise RuntimeError(f"{name} owned by unexpected driver {owner!r}")
            return owner
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Expected exactly one OEM FF-A device, found {matches}")
        time.sleep(0.5)


def parse_kv(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for tok in text.split():
        if "=" in tok:
            k, v = tok.split("=", 1)
            out[k] = v
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Load dgx_spark_fan with host DMI identity pins")
    ap.add_argument("--ko", type=Path, help="Load an explicit signed .ko via insmod instead of modprobe")
    ap.add_argument("--read-only", action="store_true", help="Pass read_only=1 (zero EC writes)")
    ap.add_argument("--lease-sec", type=int, default=10, help="Auto-clear lease seconds (5..60)")
    ap.add_argument("--no-auto-renew", action="store_true", help="Pass auto_renew=0 (Stage 2 expiry probe only)")
    args = ap.parse_args()

    dmi = read_dmi()
    if (dmi["sys_vendor"], dmi["product_name"], dmi["board_name"], dmi["bios_version"]) != (
        "NVIDIA",
        "NVIDIA_DGX_Spark",
        "P4242",
        EXPECTED_BIOS,
    ):
        raise RuntimeError(f"Unsupported platform or BIOS: {dmi}")
    verify_esrt()
    owner = verify_ffa_owner()

    params = [
        f"expected_serial={dmi['product_serial']}",
        f"expected_bios={EXPECTED_BIOS}",
        f"expected_uuid={dmi['product_uuid']}",
        f"lease_sec={args.lease_sec}",
        f"read_only={'1' if args.read_only else '0'}",
        f"auto_renew={'0' if args.no_auto_renew else '1'}",
    ]
    cmd = ["insmod", str(args.ko), *params] if args.ko else ["modprobe", "dgx_spark_fan", *params]
    print(f"Loading dgx_spark_fan (arm-ffa OEM owner={owner}, read_only={args.read_only})", flush=True)

    # Bounded retry only for transient -EBUSY (mailbox busy at boot); fail fast on trust/EC errors.
    for attempt in range(1, 4):
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode == 0:
            break
        err_text = (res.stderr or res.stdout).strip()
        if "Device or resource busy" in err_text and attempt < 3:
            print(f"Transient busy on attempt {attempt}; retrying in 1s...", file=sys.stderr, flush=True)
            time.sleep(1.0)
            continue
        if err_text:
            print(err_text, file=sys.stderr, flush=True)
        return res.returncode

    if not SYSFS_STATUS.exists():
        raise RuntimeError(f"Missing expected sysfs status at {SYSFS_STATUS}")
    status_line = SYSFS_STATUS.read_text().strip()
    kv = parse_kv(status_line)
    want_ro = "1" if args.read_only else "0"
    if kv.get("read_only") != want_ro or kv.get("owner_error") != "0":
        raise RuntimeError(f"Loaded module state mismatch: {status_line}")
    print(status_line, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
