# Engineering Proposal & Bug Report for NVIDIA's DGX Spark Team

**Target hardware:** NVIDIA DGX Spark Founders Edition (`P4242`)
**Tested platform:** BIOS `5.36_0ACUM028`, EC `3.13.7` (`0x03000d07`), SoC `2.158.15` (`0x02009e0f`), Ubuntu kernel `7.0.0-1025-nvidia`, driver `580.178.04`, Secure Boot enabled (`lockdown=integrity`), `nvidia-ffa-ec` bound on `arm-ffa-17`.

---

## Context

We operate a 3-node DGX Spark cluster (two 1-year-old units and one brand-new unit) running 24/7 distributed (`TP3`) LLM inference. In a controlled 3-arm same-model A/B benchmark (`DeepSeek-V4.1-Flash-1214` TP3, `C=6` deterministic workload, uncapped stock clocks), stock EC `3.13.7` stayed at 30% duty through `77.7 C` and refused to leave 40% (`2,844 to 2,890 RPM`) all the way through **`89.5 C`**, forcing an `89 C` safety abort in **104.4 seconds** on the 1-year-old units. Turning SparkBreeze ON immediately cooled all three units from `89.5 C` down to `51.8 to 54.9 C` in **49.4 seconds**.

Building on community work (`pandamask2023`, `darshwizard`, `evanwtf` / `evandhoffman` PR #20, `christopherowen`), we packaged and validated **SparkBreeze** (`dgx_spark_fan` v1.0.0), a minimal non-binding `faux_device` DKMS module + systemd daemon that leaves `nvidia-ffa-ec` bound and keeps Secure Boot enabled.

Across the identical 60-minute uncapped A/B arm (Arm 2), SparkBreeze alone turned that 1.8-minute thermal runaway into a flat, throttle-free 60-minute soak (`80.8 / 79.4 / 67.6 C` med CPU, `64 / 64 / 60 C` med GPU, `136.9 tok/s`, `0` SW/HW thermal throttles, `0` EC errors). Pairing SparkBreeze with optional `3,300/2,300 MHz` efficiency caps (Arm 3) held **98.0%** of decode throughput (`134.2 tok/s`) while cutting fleet GPU power **-31.9%** (`118.6 -> 80.8 W`), holding all three units flat at **69.7 / 68.7 / 61.4 C CPU** and **59 / 59 / 56 C GPU**, and never reaching Level 4 (100% fan). Across >100,000 combined EC transactions (including a 19.7-hour continuous soak and a 64-minute `C=2..8` coding-agent stress test), `dgx_spark_fan` logged **`0` EC errors**.

We would much rather retire our out-of-tree DKMS module in favor of official, supported `nvidia-ffa-ec` controls. Below are two concrete feature requests and one deterministic firmware bug report for the DGX Spark Linux & EC engineering teams.

---

## Request 1: Native Fan-Profile or Thermal-Floor Interface in `nvidia-ffa-ec`

Expose a supported, bounded cooling-profile selector directly in NVIDIA's in-tree `nvidia-ffa-ec` driver (via standard Linux `hwmon` or `platform_profile` sysfs):

- **`quiet` (default):** Current factory curve (~2,100 to 2,900 RPM acoustic priority for desktop use).
- **`balanced` / `cluster`:** Gradual 24/7 ramp reaching ~54% duty (~3,500 RPM) around 58 to 60 C and ~75% (~4,350 RPM) around 72 C.
- **`performance` / `max`:** Earlier escalation for dense rack deployments or compute-heavy sustained loads.

Why this is low-risk for NVIDIA:
- Keeps all thermal protection and EC safety ceilings strictly inside NVIDIA firmware (`nvidia-ffa-ec` + EC `3.13.7`).
- Eliminates the need for third-party out-of-tree kernel modules, MOK enrollment, and concurrent FF-A shared-page access.
- Directly answers the long-running developer community request in NVIDIA Developer Forums thread `386805`.

---

## Request 2: Document EC `3.13.7` / SoC `2.158.15` Watchdog / Fallback Guarantee

In live host-silence testing (`auto_renew=0`, sending one `cmd 0x10` frame followed by 35 seconds of zero Linux writes), we observed SoC `2.158.15` autonomously overwriting the input back to physical sensing within **~3 to 6 seconds**, returning fans to stock 30% duty by **~24 seconds** with zero OS involvement.

If `nvidia-ffa-ec` adds a leased thermal floor or profile override, documenting the hardware watchdog timeout guarantees that cluster operators can rely on deterministic fail-safe recovery even across a kernel panic or host hang.

---

## Bug Report (3/3 Reproducible): Shim MokManager Warm-Reboot EC Latch

- **Reproducibility:** 3 out of 3 P4242 DGX Sparks (`BIOS 5.36_0ACUM028`, `EC 3.13.7`, `SoC 2.158.15`, `7.0.0-1025-nvidia`, Secure Boot ON).
- **Trigger:** Queue any MOK via `mokutil --import`, reboot into the blue UEFI Shim MokManager UI, enroll the key, and choose **Reboot** (warm reset from MokManager).
- **Observed failure on next Linux boot:**
  - `/sys/class/rtc/rtc0/date` and `/sys/class/rtc/rtc0/time` both fail with `Input/output error`.
  - Stock ACPI `hwmon` `fan*_input` readings return `0` RPM.
  - FF-A EC mailbox transactions return `-EREMOTEIO` (`errno 5`).
- **Workaround:** `sudo poweroff` followed by unplugging AC power for **60 seconds** clears the latch 100% cleanly on all 3 units. Subsequent normal Linux reboots (not entering MokManager) do not trigger the bug.
- **Impact:** Affects any DGX Spark user enrolling a Secure Boot MOK for *any* legitimate DKMS driver (not just fan control), leaving stock RTC and ACPI fan telemetry dead until a full AC cold drain.
