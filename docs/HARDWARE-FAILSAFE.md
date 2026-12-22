# Empirical Hardware Fail-Safe Verification (EC 3.13.7 + SoC 2.158.15)

A core safety concern with any host-driven EC temperature-input method (`cmd 0x10`, `0x06000800`) is: **what happens if the Linux kernel freezes hard mid-override and stops writing `0` to release the EC?**

We tested this directly on a live NVIDIA DGX Spark Founders Edition (`P4242`, BIOS `5.36_0ACUM028`, EC `3.13.7`, SoC `2.158.15`, kernel `7.0.0-1025-nvidia`, Secure Boot ON) using `scripts/stage2-live-test.sh`.

## Summary of Results

1. **Part A (10-second kernel lease auto-release):** With `auto_renew=1` and `lease_sec=10`, stopping userspace writes caused the kernel module to automatically send `policy_deci_c=0` at `t=10 s`, cleanly releasing EC control (`active=0`, `changed=0`, `restore_error=0`) with smooth 1%/s duty ramp-down back to stock 30% (~2,260 / 2,305 RPM).
2. **Part B (35-second total host silence, `auto_renew=0`):** After sending **exactly one** `policy_deci_c=910` frame (`sent=1`), Linux sent **zero** further writes for 35 seconds (simulating a hard OS freeze).
   - At `t=3 s`, duty reached `49%` (`2,869 / 2,967 RPM`).
   - Between `t=3 s` and `t=6 s`, **SoC `2.158.15` firmware autonomously overwrote `cmd 0x10` with real physical temperature (`47.8 C`)**, and EC duty began ramping back down (`46% -> 43% -> 40% -> 37% -> 34% -> 31% -> 30%`) while `sent` stayed fixed at `1`.
   - By **`t=24 s`**, fans were 100% back at stock 30% cooling (`2,256 / 2,308 RPM`) with zero host writes, 11 full seconds before the 35-second kernel lease even fired (`t=36 s`, `sent=2`).

## Sanitized Live Trace (Part B: `auto_renew=0`, `lease_sec=35`)

Hardware: `P4242` (serial redacted), `owner=nvidia-ffa-ec`, `read_only=0`, `last_error=0`, `restore_error=0`, `rpc_busy_retries=0`, `send_retries=0`, `readback_conflicts=0`, `native_conflicts=0` on every sample.

| Sample | Elapsed | Hottest Zone | ACPI / EC Fan RPM | EC Duty | Driver `sent` | Kernel `lease_ms` | Observation |
|---|---:|---:|---|---:|---:|---:|---|
| `SILENCE_PRE` | pre | 47.8 C | 2,261 / 2,305 | 30% | 0 | 0 | Baseline stock cooling |
| `SILENCE_T0` | 0 s | 47.8 C | 2,261 / 2,305 | 30% | **1** | 34,994 | Single `910` write sent; host goes silent |
| `SILENCE_3s` | 3 s | 47.8 C | 2,869 / 2,967 | **49%** | **1** | 31,981 | Fans ramping up from single write |
| `SILENCE_6s` | 6 s | 47.8 C | 3,129 / 3,257 | **46%** | **1** | 28,970 | **SoC already reverted `cmd 0x10` to real temp; duty dropping** |
| `SILENCE_9s` | 9 s | 47.8 C | 3,001 / 3,107 | 43% | **1** | 25,958 | Steady -1%/s EC ramp-down, zero Linux writes |
| `SILENCE_12s` | 12 s | 47.8 C | 2,851 / 2,951 | 40% | **1** | 22,947 | Continuing down |
| `SILENCE_15s` | 15 s | 47.8 C | 2,714 / 2,798 | 37% | **1** | 19,935 | Continuing down |
| `SILENCE_18s` | 18 s | 47.8 C | 2,548 / 2,622 | 34% | **1** | 16,922 | Continuing down |
| `SILENCE_21s` | 21 s | 47.9 C | 2,376 / 2,435 | 31% | **1** | 13,909 | Nearly at baseline |
| `SILENCE_24s` | 24 s | 47.9 C | **2,256 / 2,308** | **30%** | **1** | 10,897 | **Back to stock cooling with zero Linux writes** |
| `SILENCE_33s` | 33 s | 48.7 C | 2,251 / 2,301 | 30% | **1** | 1,862 | Stable at stock 30% |
| `SILENCE_36s` | 36 s | 48.7 C | 2,250 / 2,299 | 30% | **2** | 0 | Kernel 35 s lease sends explicit `0` (`active=0`) |

## Measured Profile A Steps (Part A: Renewed Every 2 s)

| Command (`policy_deci_c`) | Observed EC Duty | Steady-State Fan RPM (P4242) | Time to Settle |
|---:|---:|---|---:|
| `0` (stock) | 30% | 2,255 / 2,305 RPM | baseline |
| `830` | 40% | ~2,780 / 2,880 RPM | ~4 to 6 s |
| `910` | 54% | **3,438 / 3,612 RPM** | ~6 to 8 s |
| `970` | 75% | **4,207 / 4,464 RPM** | ~6 to 8 s |
| `1010` | 100% | ~5,000 / 5,291 RPM | ~8 to 10 s |

Post-test checks verified `arm-ffa-17` remained bound to `nvidia-ffa-ec`, `/sys/class/rtc/rtc0/time` ticked normally, and `dgx_spark_fan` unloaded with `restore=0 changed=0`.

## Scope Limitation

This is an empirical proof on `P4242` with BIOS `5.36_0ACUM028`, EC `3.13.7`, and SoC `2.158.15`. Because the SoC and EC firmware are closed-source, future firmware updates could change this timeout behavior; SparkBreeze therefore pins exact BIOS, EC, and SoC ESRT versions in `load_driver.py` and `spark_fan_daemon.py` rather than assuming forward compatibility.
