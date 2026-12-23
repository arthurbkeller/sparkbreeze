# SparkBreeze

Hardened, Secure-Boot-friendly, non-binding EC `3.13.7` fan controller (`DKMS` + `systemd`) for **NVIDIA DGX Spark (Founders Edition P4242)** running Ubuntu kernel `7.0.0-1025-nvidia` and newer.

On DGX Spark EC `3.13.7`, the factory fan curve keeps dual blowers below ~2,900 RPM even while sustained 24/7 inference pushes SoC temperatures past 80 to 87 C. Kernel `7.0.0-1025-nvidia` also binds NVIDIA's built-in `nvidia-ffa-ec` driver to `arm-ffa-17` with `suppress_bind_attrs = true`, breaking older fan tools that tried to unbind the FF-A device.

**SparkBreeze solves this cleanly without fighting the kernel or weakening platform security:**
- **Leaves `nvidia-ffa-ec` bound and untouched** on `arm-ffa-17` (`bus_find_device` + `faux_device` coexistence pattern).
- **Keeps UEFI Secure Boot enabled** with automated per-node MOK generation, DKMS module signing, and fingerprint verification.
- **Gradual 5-step 24/7 longevity curve** that ramps smoothly to ~3,500 RPM cruise at 58 C (with secondary NVMe and ConnectX `mlx5` thermal escalation and 4 C / 60 s downward hysteresis).
- **Empirically verified hardware fail-safe** on EC `3.13.7` + SoC `2.158.15`: even under total Linux silence (`auto_renew=0`), the SoC overwrites `cmd 0x10` with real temperature within ~3 to 6 s and returns fans to stock cooling by ~24 s ([docs/HARDWARE-FAILSAFE.md](docs/HARDWARE-FAILSAFE.md)).
- **Strictly fan-only:** Zero CPU frequency, GPU clock, voltage, firmware-flash, or ACPI `cooling_device` writes (verified by static AST tests).

---

## Live 3-Node DGX Spark (TP3) Results

Measured across 3x DGX Spark Founders Edition (`P4242`, kernel `7.0.0-1025-nvidia`, Secure Boot ON, EC `3.13.7`) running sustained 3-node TP3 `DeepSeek-V4.1-Flash-1214` inference, including a **64+ minute continuous multi-stream coding-agent stress test** (`C=2` through full `8/8` saturation, 469 completed LLM turns + 90 live interactive probes, contexts up to 124.6K tokens) and a **19.7-hour continuous per-zone soak** (~3 hours heavy active load, 7,085+ samples/node, **0 EC errors**).

![Before vs After Thermal Comparison](docs/assets/before-after-thermal-comparison.png)

![64-Minute Continuous Multi-Stream TP3 Soak](docs/assets/soak-64m-timeseries.png)

### Headline Gains (64-Min Nonstop Load & 19.7-Hour Soak)
- **Flat thermal equilibrium:** Over 64+ nonstop minutes across 5 concurrency arms (`C=2`, `C=4`, `C=6`, `C=8`, `C=6 @ T=0.6`), all 3 nodes held a flat plateau at **69 to 70 C CPU/SoC** (Nodes 1 & 2; max **72.7 / 72.4 C**) and **60 to 61 C CPU/SoC** (Node 3; max **61.9 C**), with GPUs at **55 to 61 C** (max **64 / 66 / 59 C**).
- **Never needed 100% fan:** Smoothly stepped `L1 -> L2 -> L3` (`3,140 to 4,464 RPM`) and **never once reached Level 4 (100% / ~5,290 RPM)** even at 8/8 full saturation and 124.6K contexts.
- **Zero errors:** **`0` EC errors (`last_error=0`, `restore_error=0`)** across all 3 nodes over 19.7 continuous hours (~21,300 logged samples, >50,000 EC transactions), **`0` KV preemptions**, and `12.8 to 15.0 GiB` RAM continuously free per node.
- **Honest two-factor attribution:** Compared to our prior continuous setup (TensorFold TP3 + stock EC `3.13.7`, which climbed to `84.1 to 87.1 C` in ~60 to 76 s and `90.5 C` at 128K), roughly half the drop (`~4 to 10 C` peak, `-35%` GPU watts) came from engine efficiency (`vLLM 0.35` + TileLang) and the other half (`~4 to 6 C` extra sustained `p95`/peak drop, `4.6x` faster cooldown, flat `<= 72.7 C` ceiling) came directly from SparkBreeze.

### Three-Way Matched Comparison (`C1/C4/C8` Continuous Decode)

GB10 exposes **CPU/SoC** temperatures across 7 ACPI thermal zones (`TSOC`, `TS0E`/`TS0P`/`TS1E`/`TS1P` CPU clusters, `TGPU`, `TUNC`) and **GPU die** temperature via `nvidia-smi`; both are reported separately below:

| Metric (3-Spark TP3 Load) | Stock EC 3.13.7 (`3,300/2,300` caps) | Uncapped (`3,900/3,003`) + SparkBreeze | **Capped (`3,300/2,300`) + SparkBreeze** |
|---|---:|---:|---:|
| **`flash` C4 / C8 decode** | 143.4 / 191.7 tok/s | 146.3 / 194.6 tok/s | **144.2 / 192.5 tok/s** |
| **`flash-lite` C4 / C8 decode** | 186.4 / 250.5 tok/s | 194.4 / 256.3 tok/s | **193.5 / 260.2 tok/s** |
| **Node 1 CPU/SoC (`acpitz`, med / max)** | 71.5 / 76.9 C (prev stack: 87.1 C) | 79.8 / 80.6 C | **68.8 / 71.7 C** (64m max: **72.7 C**) |
| **Node 1 GPU (`nvidia-smi`, med / max)** | 61.0 / 68 C (prev stack: 76 C) | 62.0 / 63 C | **58.0 / 61 C** (64m max: **64 C**) |
| **Node 1 Fan RPM (med / max)** | 2,874 / 2,884 RPM | 5,267 / 5,291 RPM (100%) | **3,550 / 3,562 RPM** (64m L3: **4,405**) |
| **Node 2 CPU/SoC (`acpitz`, med / max)** | 69.8 / 75.8 C (prev stack: 90.5 C) | 78.8 / 80.1 C | **67.6 / 69.7 C** (64m max: **72.4 C**) |
| **Node 2 GPU (`nvidia-smi`, med / max)** | 60.0 / 70 C (prev stack: 71 C) | 63.0 / 65 C | **58.0 / 60 C** (64m max: **66 C**) |
| **Node 2 Fan RPM (med / max)** | 2,916 / 2,931 RPM | 4,464 / 5,291 RPM (100%) | **3,594 / 3,607 RPM** (64m L3: **4,464**) |
| **Node 3 CPU/SoC (`acpitz`, med / max)** | 61.2 / 66.6 C (prev stack: 70.8 C) | 67.4 / 68.7 C | **58.8 / 59.7 C** (64m max: **61.9 C**) |
| **Node 3 GPU (`nvidia-smi`, med / max)** | 56.0 / 63 C (prev stack: 66 C) | 59.0 / 61 C | **54.0 / 54 C** (64m max: **59 C**) |
| **Node 3 Fan RPM (med / max)** | 2,138 / 2,145 RPM | 3,218 / 3,225 RPM (54%) | **3,210 / 3,215 RPM** (64m L2: **3,208**) |
| **Sustained GPU Power / Node** | 23.9 to 26.6 W | 36.6 to 38.1 W (+40 to +48%) | **23.9 to 29.7 W (-32 to -35%)** |
| **Inter-wave Cooldown Time** | ~112 s | ~24 s (4.6x faster) | **~24 s (4.6x faster)** |
| **EC Driver Errors (>50,000 writes)** | N/A | 0 | **0** |

Full benchmark methodology, 5-arm 64-minute torture breakdown, 19.7-hour per-zone CPU vs GPU soak tables, and GB10 sensor map: [docs/BENCHMARKS-TP3.md](docs/BENCHMARKS-TP3.md) and [examples/optional-clock-caps/](examples/optional-clock-caps/).

---

## Standing on the Shoulders of the DGX Spark Community

SparkBreeze would not exist without the reverse engineering, kernel work, and testing pioneered by the DGX Spark community. Deep thanks to:

- **[@pandamask2023](https://github.com/pandamask2023)** ([dgx-spark-fan-control-suite](https://github.com/pandamask2023/dgx-spark-fan-control-suite)): Authored the `GPL-2.0-only` `dgx_spark_fan` v0.4.1 EC `3.13.7` leased `cmd 0x10` driver (`0xc3a14` / SoC `2.158.15` transport) that our kernel module directly adapts and extends.
- **[@darshwizard](https://github.com/darshwizard)** ([spark_chill](https://github.com/darshwizard/spark_chill)): Built the open-source controller design, safety invariants, failure-injection harness, and EC `3.13.7` thermal characterization that inspired our userspace daemon.
- **[@evanwtf](https://github.com/evanwtf)** ([dgx-spark-fan-override](https://github.com/evanwtf/dgx-spark-fan-override)) and **[@evandhoffman](https://github.com/evandhoffman)** ([PR #20](https://github.com/evanwtf/dgx-spark-fan-override/pull/20)): Reverse-engineered the `arm-ffa-17` FF-A eSPI mailbox and established the non-binding `bus_find_device(&ffa_bus_type)` + `faux_device` coexistence pattern for kernel `7.0.0-1025+`.
- **[@christopherowen](https://github.com/christopherowen)** ([dgx-spark-fan-control](https://github.com/christopherowen/dgx-spark-fan-control)) and contributors (`@stefanomaxenti`, `@fabiopili`, `@infosete`): Pioneered DKMS + Secure Boot MOK signing for DGX Spark fan control, cross-firmware diagnostics, and the `spark-ds41f` TP3 serving stack used in our load validation.
- **NVIDIA Developer Forums community** (`maxeffort` and contributors in [thread 386805](https://forums.developer.nvidia.com/t/new-dgx-spark-fans-barely-speed-up-at-high-temps-and-cant-be-adjusted-critical-please-open-fan-control/386805)) for documenting stock EC `3.13.7` behavior in detail.

See [ACKNOWLEDGMENTS.md](ACKNOWLEDGMENTS.md) for the complete lineage and technical attribution.

---

## Gradual 5-Step 24/7 Curve

EC `3.13.7` (`cmd 0x10`, `0x06000800`) responds in 5 discrete Profile A duty steps. SparkBreeze polls all ACPI thermal zones, GPU temperature (`nvidia-smi`), NVMe (`hwmon`), and ConnectX (`mlx5` `hwmon`) every 2 seconds:

| Level | Hottest SoC / GPU | NVMe | ConnectX (`mlx5`) | `policy_deci_c` | Duty | Measured RPM (P4242) |
|---:|---:|---:|---:|---:|---:|---|
| 0 | `< 50 C` | `< 58 C` | `< 70 C` | `0` (stock, 0 bus writes) | 30% | ~2,100 to 2,300 RPM |
| 1 | `>= 50 C` | `>= 58 C` | `>= 70 C` | `830` | 40% | ~2,780 to 2,880 RPM |
| 2 | `>= 58 C` | `>= 65 C` | `>= 80 C` | `910` | 54% | **~3,210 to 3,610 RPM** |
| 3 | `>= 72 C` | `>= 72 C` | `>= 88 C` | `970` | 75% | ~4,210 to 4,470 RPM |
| 4 | `>= 80 C` (or fault) | `>= 78 C` | `>= 95 C` | `1010` | 100% | ~5,000 to 5,290 RPM |

- **Immediate step-up**, **damped step-down** (`4 C` below threshold held for `60 s`) to eliminate fan hunting.
- **Hard safety invariant:** Whenever active, `policy_deci_c` is always `max(step_deci_c, ceil(hottest_c * 10))`, so the EC is never fed a cooler temperature than physical reality.
- **Triple-layer fail-safe:** `systemd` `WatchdogSec=15` + fault-preserves-`1010` -> 10 s kernel lease auto-clear (`0`) -> ~3 to 6 s autonomous SoC `2.158.15` hardware revert.

---

## Supported Hardware & Strict Preflight

SparkBreeze intentionally fails closed if platform identity does not match the exact hardware/firmware we qualified:

| Field | Qualified Value |
|---|---|
| Platform | NVIDIA DGX Spark Founders Edition (`NVIDIA_DGX_Spark` / `P4242`) |
| BIOS | `5.36_0ACUM028` |
| EC Firmware (ESRT) | `3.13.7` (`0x03000d07`) |
| SoC Firmware (ESRT) | `2.158.15` (`0x02009e0f`) |
| Kernel | Ubuntu `7.0.0-1025-nvidia` (Secure Boot enabled, `lockdown=integrity`) |
| Built-in FF-A Driver | `nvidia-ffa-ec` (remains bound on `arm-ffa-17`) |

> **Coexistence note:** Do not run SparkBreeze concurrently with another out-of-tree FF-A mailbox writer (`nvfancontrol`, `spark_chill`, `dgx-fan-control`, or `sparkfan`). SparkBreeze checks for conflicting systemd units at startup and refuses to run if one is active.

---

## Quick Start

### 1. Run local unit & static safety tests (no root, no hardware writes)

```bash
python3 tests/test_daemon.py
```

### 2. Install on a single DGX Spark

```bash
sudo ./scripts/bootstrap-node.sh
```

What `bootstrap-node.sh` does:
1. Verifies kernel headers, package integrity, and installs `dkms` if missing.
2. Generates a local RSA-2048 MOK keypair under `/var/lib/sparkbreeze/mok/` (or reuses an existing verified pair) and configures DKMS auto-signing in `/etc/dkms/framework.conf.d/sparkbreeze-sign.conf`.
3. Builds, signs, installs, and verifies `dgx-spark-fan/0.5.1` via DKMS.
4. Installs `load_driver.py`, `spark_fan_daemon.py`, and both `systemd` units.
5. If the MOK is already enrolled in UEFI, starts both services immediately and verifies `/run/spark-fan/status.json`. Otherwise, queues the exact MOK fingerprint via `mokutil --import` (60 s timeout) and arms both services to auto-start after enrollment.

*(Pass `--no-reboot` to stage multiple nodes before plugging in a monitor + keyboard for MOK enrollment.)*

### IMPORTANT: Shim MokManager Warm-Reboot EC Latch (First-Time MOK Enrollment Only)

Across **3 out of 3** P4242 DGX Sparks (BIOS `5.36_0ACUM028`, EC `3.13.7`), the warm reboot immediately after enrolling a new MOK in the blue UEFI Shim MokManager screen leaves the EC mailbox latched:
- Symptoms: `/sys/class/rtc/rtc0/time` returns `Input/output error`, stock ACPI `fan*_input` reads `0`, and `spark-fan-module.service` fails cleanly with `-EREMOTEIO`.
- Deterministic fix: run `sudo poweroff`, unplug AC power for **60 seconds**, then plug back in and boot. Both `spark-fan-module.service` and `spark-fan.service` auto-start cleanly on cold boot. Normal Linux reboots afterward do not trigger this latch.

See [docs/MOKMANAGER-EC-LATCH.md](docs/MOKMANAGER-EC-LATCH.md) for the full diagnostic record.

### 3. Optional staged verification & multi-node deployment

- **Zero-write read-only verification (`read_only=1`):** `sudo ./scripts/stage1-readonly.sh`
- **Live step + 35 s hardware host-silence fail-safe test:** `sudo ./scripts/stage2-live-test.sh`
- **Stage verified tarball across multiple Sparks:** `./scripts/deploy-fleet.sh user@spark1 user@spark2 user@spark3`

### 4. Inspect live status & collect multi-day soak logs

```bash
cat /run/spark-fan/status.json
cat /sys/devices/faux/dgx_spark_fan/status
journalctl -u spark-fan.service -n 30 --no-pager

# Optional read-only 24/7 telemetry logger (per-zone CPU/SoC, GPU, NVMe, mlx5, RPM, watts):
python3 tools/telemetry_logger.py --interval-s 10

# Summarize multi-node soak logs into anonymized Markdown or JSON:
python3 tools/summarize_soak.py ~/node1-logs ~/node2-logs ~/node3-logs
```

---

## Note to NVIDIA's DGX Spark Team

We built SparkBreeze because 24/7 cluster operators needed predictable cooling on current firmware without disabling Secure Boot, and we would happily retire this out-of-tree module once official support exists. Our concrete feature proposal (selectable fan profiles / bounded `hwmon` thermal floor in `nvidia-ffa-ec`) and the 3/3 Shim MokManager warm-reboot EC latch bug report are documented in [docs/NVIDIA-PROPOSAL.md](docs/NVIDIA-PROPOSAL.md).

---

## License & Disclaimer

Licensed under **GPL-2.0-only** ([LICENSE](LICENSE)), preserving the license of the upstream `dgx_spark_fan` kernel module.

Use at your own risk. This project is an independent community tool and is not affiliated with or endorsed by NVIDIA Corporation.
