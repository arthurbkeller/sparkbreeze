# Engineering Proposal & Bug Report for NVIDIA's DGX Spark Team

**Target hardware:** NVIDIA DGX Spark Founders Edition (`P4242`)
**Tested platform:** BIOS `5.36_0ACUM028`, EC `3.13.7` (`0x03000d07`), SoC `2.158.15` (`0x02009e0f`), Ubuntu kernel `7.0.0-1025-nvidia`, driver `580.178.04`, Secure Boot enabled (`lockdown=integrity`), `nvidia-ffa-ec` bound on `arm-ffa-17`.

---

## Context

We operate a 3-node DGX Spark cluster running 24/7 distributed (`TP3`) LLM inference. Under stock EC `3.13.7`, the dual blowers remain near ~2,100 to 2,900 RPM even as sustained SoC temperatures climb into the 80 to 87 C range, with slow post-load cooldowns (~112 s between benchmark waves).

Building on community work (`pandamask2023`, `darshwizard`, `evanwtf` / `evandhoffman` PR #20, `christopherowen`), we packaged and validated **SparkBreeze** (`dgx_spark_fan` v0.5.1), a minimal non-binding `faux_device` DKMS module + systemd daemon that leaves `nvidia-ffa-ec` bound and keeps Secure Boot enabled.

Across all three units under a **64+ minute nonstop multi-stream TP3 coding-agent stress test** (`C=2` through full `8/8` saturation, `469` LLM turns, contexts up to `124.6K` tokens) and a **19.7-hour continuous soak** (~3 hours heavy active load, `7,085+` samples/node), SparkBreeze's gradual 5-step curve held all three units flat at **60 to 70 C CPU/SoC** (peaks `72.7 / 72.4 / 61.9 C`) and **55 to 61 C GPU** (peaks `64 / 66 / 59 C`), never once required Level 4 (100% fan), cut cooldown times **4.6x**, and logged **`0` EC errors** across >50,000 live transactions.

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
