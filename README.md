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

## Controlled 3-Arm Same-Model A/B Benchmark (3x DGX Spark TP3, 60 Min / Arm)

To isolate cooling from engine/model differences, we ran a controlled **3-arm, 60-minute-per-arm A/B benchmark** on the exact same model (`DeepSeek-V4.1-Flash-1214` TP3 on `vLLM 0.35`), deterministic 6-stream workload (`C=6`, `T=0.6`, `max_tokens=768`, 5-second synchronized per-zone telemetry + `nvidia-smi` thermal throttle counters, `89.0 C` SoC / `84 C` GPU safety abort) across **two 1-year-old 24/7 Sparks (Nodes 1 & 2) and one brand-new Spark (Node 3)**:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/ab-3arm-60m-comparison-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/ab-3arm-60m-comparison.png">
  <img alt="Controlled 3-Arm 60-Minute A/B Comparison" src="docs/assets/ab-3arm-60m-comparison-dark.png">
</picture>

| Metric (Same Model, Same `C=6` Workload) | Arm 1: Factory Stock (`3.9/3.0 GHz`, Stock EC `3.13.7`) | Arm 2: SparkBreeze Only (`3.9/3.0 GHz`, `v0.5.1`) | **Arm 3: SparkBreeze + Caps (`3.3/2.3 GHz`, `v0.5.1`)** |
|---|---:|---:|---:|
| **Duration / Outcome** | **ABORTED at 104.4 s (1.8 min)** | **Full 60.2 min (`644` turns)** | **Full 60.3 min (`632` turns)** |
| **Decode Throughput (`tok/s` avg)** | 126.9 tok/s (until abort) | **136.9 tok/s** (`494,185` tok) | **134.2 tok/s (98.0%)** (`485,022` tok) |
| **Fleet GPU Power / Efficiency** | 134.0 W med (104 s ramp) | 118.6 W (`1.15 tok/s/W`) | **80.8 W (-31.9%) (`1.66 tok/s/W`, +43.9%)** |
| **Node 1 (1 yr) CPU/SoC (med / p95 / max)** | 85.0 / 88.9 / **89.5 C (abort)** | 80.8 / 82.2 / 83.7 C | **69.7 / 70.6 / 72.5 C** |
| **Node 1 (1 yr) GPU / Power / Fan** | 72 C max / 46.0 W / **stuck 2,844 RPM** | 64 med (69 max) / 39.9 W / 5,199 RPM (L4) | **59 med (64 max) / 27.7 W / 4,369 RPM (L3)** |
| **Node 2 (1 yr) CPU/SoC (med / p95 / max)** | 82.8 / 86.9 / **89.0 C** | 79.4 / 80.7 / 81.9 C | **68.7 / 69.8 / 71.7 C** |
| **Node 2 (1 yr) GPU / Power / Fan** | 77 C max / 46.0 W / **stuck 2,890 RPM** | 64 med (71 max) / 40.0 W / 5,212 RPM (L4) | **59 med (65 max) / 27.3 W / 4,411 RPM (L3)** |
| **Node 3 (new) CPU/SoC (med / p95 / max)** | 70.2 / 73.7 / 74.2 C | 67.6 / 70.8 / 72.0 C | **61.4 / 61.9 / 62.4 C** |
| **Node 3 (new) GPU / Power / Fan** | 68 C max / 42.0 W / **stuck 2,122 RPM** | 60 med (68 max) / 38.7 W / 3,891 RPM (L3) | **56 med (60 max) / 25.8 W / 3,194 RPM (L2)** |
| **SW/HW Thermal Throttles / EC Errors** | 0 / 0 (aborted before HW throttle) | **0 / 0** | **0 / 0** |

### Headline Findings
- **Stock EC `3.13.7` fails uncapped sustained load on 1-year-old units:** In Arm 1, stock EC stayed at 30% duty through `77.7 C` and refused to leave 40% (`2,844 to 2,890 RPM`) all the way through **`89.5 C`**, triggering our safety abort in **104.4 seconds**. Re-enabling SparkBreeze dropped all 3 Sparks from `89.5 C` to `51.8 to 54.9 C` in **49.4 seconds**.
- **Pure SparkBreeze effect (Arm 1 -> Arm 2, identical uncapped clocks):** Turns a 1.8-minute thermal runaway into a flat, zero-throttle 60-minute soak (`80.8 / 79.4 / 67.6 C` med CPU, `64 / 64 / 60 C` med GPU, `136.9 tok/s`, `0` EC errors).
- **Optional clock caps + SparkBreeze (Arm 2 -> Arm 3):** Retains **98.0%** of uncapped throughput (`134.2` vs. `136.9 tok/s`) while cutting fleet GPU power **-31.9%** (`+43.9%` tok/s per GPU watt), dropping CPU/SoC another **-10.7 to -11.1 C** on 1-year-old nodes (to `69.7 / 68.7 C` med), dropping GPU die `-5 C`, and lowering fan speed by `~700 to 830 RPM` (`L3` on aged nodes, `L2 / 3,194 RPM` on brand-new Node 3).
- **1-year-old vs. brand-new hardware baseline:** At identical per-node wattage (`~39 to 40 W` uncapped, `~26 to 28 W` capped), 1-year-old Nodes 1 & 2 ran **11.8 to 13.2 C hotter** uncapped (`7.3 to 8.3 C` capped) than brand-new Node 3, with `TS1P`/`TSOC` showing the largest aging delta. A brand-new Spark can mask stock EC `3.13.7` sluggishness until TIM aging sets in.

---

## Multi-Day Real-World Soak (64-Min Saturation & 19.7-Hour Continuous Log)

Beyond the controlled 3-arm A/B, we validated the production setup across a **64+ minute continuous multi-stream coding-agent stress test** (`C=2` through full `8/8` saturation, 469 completed LLM turns + 90 live interactive probes, contexts up to 124.6K tokens) and a **19.7-hour continuous per-zone soak** (~3 hours heavy active load, 7,085+ samples/node, **0 EC errors**).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/before-after-thermal-comparison-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/before-after-thermal-comparison.png">
  <img alt="Before vs After Thermal Comparison" src="docs/assets/before-after-thermal-comparison-dark.png">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/soak-64m-timeseries-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/soak-64m-timeseries.png">
  <img alt="64-Minute Continuous Multi-Stream TP3 Soak" src="docs/assets/soak-64m-timeseries-dark.png">
</picture>

- **Flat thermal equilibrium:** Over 64+ nonstop minutes across 5 concurrency arms (`C=2`, `C=4`, `C=6`, `C=8`, `C=6 @ T=0.6`), all 3 nodes held **69 to 70 C CPU/SoC** (Nodes 1 & 2; max **72.7 / 72.4 C**) and **60 to 61 C CPU/SoC** (Node 3; max **61.9 C**), with GPUs at **55 to 61 C**, **never once needing Level 4 (100% fan)**.
- **Zero errors:** **`0` EC errors (`last_error=0`, `restore_error=0`)** across >100,000 combined EC transactions, **`0` KV preemptions**, and `12.5 to 15.0 GiB` RAM continuously free per node.

Full 3-arm A/B dataset, per-zone CPU cluster vs. GPU breakdown, 64-minute torture tables, and GB10 sensor map: [docs/BENCHMARKS-TP3.md](docs/BENCHMARKS-TP3.md) and [examples/optional-clock-caps/](examples/optional-clock-caps/).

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
