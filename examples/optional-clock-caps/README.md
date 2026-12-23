# Optional GB10 Clock Efficiency Caps (Decoupled from SparkBreeze)

SparkBreeze itself (`kernel/dgx_spark_fan.c` and `daemon/spark_fan_daemon.py`) **never** writes to CPU frequency limits, GPU clock locks, or ACPI cooling devices. That separation is enforced by static AST checks in [tests/test_daemon.py](../../tests/test_daemon.py).

This optional standalone example documents the efficiency finding from our 3-node DGX Spark (TP3) sustained LLM benchmarks:

- In a controlled 3-arm same-model 60-minute A/B (`C=6`, `DeepSeek-V4.1-Flash-1214` TP3), wide-open stock clocks (`3,900 MHz` CPU / `3,003 MHz` GPU ceiling) with SparkBreeze delivered `136.9 tok/s` at `118.6 W` fleet GPU power (`39.9 / 40.0 / 38.7 W` med), pushing 1-year-old nodes to `80.8 / 79.4 C` CPU (`5,199 / 5,212 RPM` L4).
- Adding `3,300 MHz` perf CPU + `300 to 2,300 MHz` GPU caps retained **98.0% of 60-minute throughput** (`134.2 tok/s`) while cutting fleet GPU power **-31.9%** (`80.8 W`, **+43.9% tokens/sec per GPU watt**), dropping CPU/SoC temperatures **-10.7 to -11.1 C** on 1-year-old nodes (`69.7 / 68.7 C` med) and `-6.2 C` on a brand-new unit (`61.4 C` med), dropping GPU die `-5 C`, and lowering fan speed by `~700 to 830 RPM` (`L3` on 1-year-old nodes, `L2 / 3,194 RPM` on brand-new Node 3).
- **NVML readback settle note:** When applying `nvidia-smi -lgc 300,2300` while an active CUDA/vLLM server holds P0 (`~2,405 to 2,418 MHz`), `nvidia-smi --query-gpu=clocks.gr` can take ~0.5 to 2 seconds to reflect the slewed-down `2,281 MHz` step. If your wrapper validates `clocks.gr <= 2300` immediately after `-lgc`, allow a brief settle loop before failing.

See [docs/BENCHMARKS-TP3.md](../../docs/BENCHMARKS-TP3.md) for the complete dataset and charts.

## One-Off Usage (Reverts on Reboot)

Apply:

```bash
sudo ./apply-efficiency-caps.sh
```

Revert immediately:

```bash
sudo ./reset-efficiency-caps.sh
```

## Optional Boot Persistence (`systemd`)

```bash
sudo install -d -m 0755 /usr/local/lib/spark-clock-caps
sudo install -m 0755 apply-efficiency-caps.sh reset-efficiency-caps.sh /usr/local/lib/spark-clock-caps/
sudo install -m 0644 spark-clock-caps.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now spark-clock-caps.service
```

Stopping the service cleanly restores hardware defaults via `ExecStop`.
