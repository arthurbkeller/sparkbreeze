# Optional GB10 Clock Efficiency Caps (Decoupled from SparkBreeze)

SparkBreeze itself (`kernel/dgx_spark_fan.c` and `daemon/spark_fan_daemon.py`) **never** writes to CPU frequency limits, GPU clock locks, or ACPI cooling devices. That separation is enforced by static AST checks in [tests/test_daemon.py](../../tests/test_daemon.py).

This optional standalone example documents the efficiency finding from our 3-node DGX Spark (TP3) sustained LLM benchmarks:

- Under wide-open stock clocks (`3,900 MHz` CPU / `3,003 MHz` GPU ceiling), GB10 naturally boosted to `~2,500 to 2,550 MHz` under sustained TP3 load, adding only **+1.5% to +2.2% C8 decode throughput** (`191.7 -> 194.6 tok/s`) while increasing sustained power **+39% to +48%** (`~26 W -> ~37 W`) and pushing warmer rack units past `80 C` into `5,291 RPM` (100% fan).
- Pairing `3,300 MHz` perf CPU + `300 to 2,300 MHz` GPU lock with SparkBreeze kept **~99% of uncapped C4/C8 throughput**, cut power **-32% to -35%**, dropped CPU/SoC temperatures **9 to 11 C**, and held a rock-flat **~60 to 70 C CPU / ~55 to 61 C GPU** plateau across 64+ nonstop minutes up to 8/8 full saturation without ever needing Level 4 (100% fan).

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
