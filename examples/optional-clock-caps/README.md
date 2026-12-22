# Optional GB10 Clock Efficiency Caps (Decoupled from SparkBreeze)

SparkBreeze itself (`kernel/dgx_spark_fan.c` and `daemon/spark_fan_daemon.py`) **never** writes to CPU frequency limits, GPU clock locks, or ACPI cooling devices. That separation is enforced in [tests/test_daemon.py](../../tests/test_daemon.py).

This optional standalone script documents the efficiency finding from our 3-node DGX Spark (TP3) sustained LLM benchmarks:

- Under wide-open stock clocks (`3,900 MHz` CPU / `3,003 MHz` GPU ceiling), GB10 naturally boosted to `~2,500 to 2,550 MHz` under sustained TP3 load, adding only **+1.5% to +2.2% C8 decode throughput** (`191.7 -> 194.6 tok/s`) while increasing sustained power **+39% to +48%** (`~26 W -> ~37 W`) and pushing warmer rack units past `80 C` into `5,291 RPM` (100% fan).
- Pairing `3,300 MHz` perf CPU + `300 to 2,300 MHz` GPU lock with SparkBreeze kept **~99% of uncapped C4/C8 throughput**, cut power **-32% to -35%**, dropped SoC temperatures **9 to 11 C**, and kept all three units calmly in Level 2 (`3,210 to 3,607 RPM`, 54% duty).

See [docs/BENCHMARKS-TP3.md](../../docs/BENCHMARKS-TP3.md) for the full 3-way dataset.

## Usage

Apply until next reboot:

```bash
sudo ./apply-efficiency-caps.sh
```

Revert immediately without reboot:

```bash
sudo bash -ec 'for p in /sys/devices/system/cpu/cpufreq/policy*; do cat "$p/cpuinfo_max_freq" > "$p/scaling_max_freq"; done; nvidia-smi -rgc'
```
