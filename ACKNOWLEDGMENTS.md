# Acknowledgments & Upstream Lineage

SparkBreeze is built directly on the reverse engineering, kernel drivers, firmware diagnostics, and testing discipline published by the NVIDIA DGX Spark open-source community. Every major layer of this project stands on work already proven by these developers:

## Direct Code & Architecture Lineage

1. **`@pandamask2023`** ([pandamask2023/dgx-spark-fan-control-suite](https://github.com/pandamask2023/dgx-spark-fan-control-suite))
   - Authored the `GPL-2.0-only` `dgx_spark_fan` (v0.4.1) kernel driver targeting EC `3.13.7` (`0xc3a14`) and SoC `2.158.15` (`0x93977768` / `0x93978030`) via leased `cmd 0x10` temperature-policy frames (`0x06000800`), strict canary/idle/readback/native guards, and automatic lease restoration.
   - `kernel/dgx_spark_fan.c` in SparkBreeze directly adapts and extends that `GPL-2.0-only` driver for kernel `7.0.0-1025+`.

2. **`@evanwtf`** ([evanwtf/dgx-spark-fan-override](https://github.com/evanwtf/dgx-spark-fan-override)) and **`@evandhoffman`** ([PR #20](https://github.com/evanwtf/dgx-spark-fan-override/pull/20))
   - Reverse-engineered the DGX Spark ARM FF-A eSPI (`arm-ffa-17`) OEM/packet mailbox protocol and shared-page interface.
   - Established the `bus_find_device(&ffa_bus_type)` + `faux_device` non-binding lookup pattern in PR #20 (`nvfancontrol: work on kernel 7.0.0-1025+ without binding`), allowing coexistence with NVIDIA's built-in `nvidia-ffa-ec` driver (`suppress_bind_attrs = true`) without unbinding or patching the vendor kernel.

3. **`@darshwizard`** ([darshwizard/spark_chill](https://github.com/darshwizard/spark_chill))
   - Published the open-source `spark_chill` userspace architecture, controller safety patterns, soak/failure-injection testing framework, and detailed EC `3.13.7` Profile A step measurements that informed SparkBreeze's 5-step gradual curve, hysteresis rules, and safety invariants.

4. **`@christopherowen`** ([christopherowen/dgx-spark-fan-control](https://github.com/christopherowen/dgx-spark-fan-control)) and contributors (**`@stefanomaxenti`**, **`@fabiopili`**, **`@infosete`**)
   - Pioneered DKMS packaging and Secure Boot MOK signing workflows for DGX Spark fan control, additive RPM floor design on earlier EC firmware, cross-firmware transport diagnostics, and the `spark-ds41f` 3-node TP3 serving stack used for our sustained multi-node thermal and throughput benchmarks.

## Broader Community Recognition

- **`@thewh1teagle`** ([thewh1teagle/sparkfan](https://github.com/thewh1teagle/sparkfan)) for independent kernel-gate + Rust daemon work on GB10 fan control.
- **`maxeffort` and community members on the NVIDIA Developer Forums** ([thread 386805](https://forums.developer.nvidia.com/t/new-dgx-spark-fans-barely-speed-up-at-high-temps-and-cant-be-adjusted-critical-please-open-fan-control/386805)) for publishing early EC `3.13.7` thermal traces and articulating the operational need for official DGX Spark fan profiles.

## What SparkBreeze Contributes Back

Building on the foundations above, SparkBreeze contributes:
- A hardened `v1.0.0` non-binding `dgx_spark_fan` port for kernel `7.0.0-1025+` (fixing unload ordering vs `faux_device` workqueue logging and enforcing strict active-mode tach verification).
- A strictly fan-only, `sd_notify`-watchdogged Python daemon with atomic `0644` telemetry, NVMe + ConnectX (`mlx5`) secondary escalation, fault-preserves-full-speed behavior, and static AST tests proving zero clock or ACPI cooling writes.
- An idempotent one-shot DKMS + local MOK signing bootstrap script (`--no-reboot` supported) and multi-node SHA-256 fleet staging.
- Instrumented live proof of autonomous ~3 to 6 s hardware fail-safe recovery on EC `3.13.7` + SoC `2.158.15` under total host silence.
- A 3/3 deterministic reproducer and 60-second AC drain workaround for the Shim MokManager warm-reboot EC latch on P4242.
- Matched 3-node (`TP3`) LLM inference thermal/power/throughput benchmarks showing the efficiency sweet spot of combining gradual fan control with optional `3,300 / 2,300 MHz` caps.
