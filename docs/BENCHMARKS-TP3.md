# 3-Node DGX Spark (TP3) Thermal, Power & Throughput Benchmarks

All measurements were collected on **3x NVIDIA DGX Spark Founders Edition (`P4242`)** connected in a direct RoCE triangle, running Ubuntu kernel `7.0.0-1025-nvidia` (4 KiB pages, Secure Boot ON), driver `580.178.04`, BIOS `5.36_0ACUM028`, EC `3.13.7`, SoC `2.158.15`.

Workload: 3-node Tensor Parallel (`TP3`) serving **`MoonMath-ai/DeepSeek-V4.1-Flash-1214-uncensored`** on `spark-ds41f:1221` (vLLM 0.35 + TileLang + PyNCCL + `sparknet` 0.9.4 one-shot RoCE decode, `max_model_len=262144`, `max_num_seqs=8`).

---

## 1. Controlled 3-Arm Same-Model A/B Benchmark (60 Min / Arm, Zero Confounders)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/ab-3arm-60m-comparison-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="assets/ab-3arm-60m-comparison.png">
  <img alt="Controlled 3-Arm 60-Minute A/B Comparison" src="assets/ab-3arm-60m-comparison-dark.png">
</picture>

To isolate SparkBreeze cooling and optional GB10 clock caps from any model or inference-engine change, we ran a single-variable **3-arm, 60-minute-per-arm A/B** on the exact same model (`DeepSeek-V4.1-Flash-1214` TP3 on `spark-ds41f:1221` / vLLM 0.35), deterministic 6-stream synthetic engineering-review workload (`C=6`, `T=0.6`, `max_tokens=768`, shared prefix caching + unique per-turn patches), 5-second synchronized fleet telemetry (all 7 ACPI thermal zones, `nvidia-smi` GPU die/power/clocks + `clocks_event_reasons` throttle flags, NVMe, `mlx5`, fan RPM, driver counters), and a hard safety abort ceiling (`89.0 C` CPU/SoC or `84 C` GPU).

**Hardware age baseline:** Nodes 1 and 2 have ~1 year of continuous 24/7 operation; Node 3 is brand new. All three start each arm cooled to `<= 55.0 C` CPU/SoC.

| Arm | Clocks (CPU / GPU) | Fan Control | Outcome / Runtime | Completed Turns | Gen Tokens (`tok/s` avg) | Fleet GPU Power (med) | Tokens / GPU-W | SW/HW Throttle | EC Errors |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| **Arm 1: Factory Stock** | Uncapped (`3,900/3,003`) | Stock EC `3.13.7` | **ABORTED at 104.4 s** (`89.5 C`) | 14 | 13,323 (126.9) | 134.0 W | 0.95 | 0* | 0 |
| **Arm 2: SparkBreeze Only** | Uncapped (`3,900/3,003`) | SparkBreeze `v0.5.1` | **PASS (60.2 min)** | 644 | 494,185 (**136.9**) | 118.6 W | 1.15 | **0** | **0** |
| **Arm 3: SparkBreeze + Caps** | Capped (`3,300/2,300`) | SparkBreeze `v0.5.1` | **PASS (60.3 min)** | 632 | 485,022 (**134.2**, 98.0%) | **80.8 W (-31.9%)** | **1.66 (+43.9%)** | **0** | **0** |

*\*Arm 1 triggered our external `89.0 C` software safety abort at `104.4 s` (`89.5 C` on Node 1, `89.0 C` on Node 2) before reaching GB10's hardware thermal shutdown/throttle ceiling. Turning SparkBreeze ON after the Arm 1 abort cooled all 3 nodes from `89.5 C` down to `51.8 to 54.9 C` in **49.4 seconds**.*

### Per-Node & Per-Zone Breakdown Across All 3 Arms

| Arm | Node (Age) | `TSOC` / `TS1P` (med / p95 / max) | `TS0E`/`0P`/`1E` med | `TGPU` med | GPU Die `nvidia-smi` (med / p95 / max) | GPU Power (med / max) | GPU Clock (med) | Fan RPM (med / max, level) | NVMe / `mlx5` max |
|---|---|---:|---:|---:|---:|---:|---:|---|---:|
| **Arm 1** (1.8 m abort) | Node 1 (1 yr) | 85.0 / 88.9 / **89.5 C** | 65.2 to 65.7 C | 73.8 C | 68.5 / 72 / 72 C | 46.0 / 54.2 W | 2,476 MHz | **2,835 / 2,844 (40%)** | 53.9 / 75.0 C |
| | Node 2 (1 yr) | 82.8 / 86.9 / **89.0 C** | 64.9 to 65.4 C | 73.2 C | 69.0 / 72 / 77 C | 46.0 / 54.0 W | 2,492 MHz | **2,881 / 2,890 (40%)** | 54.9 / 73.0 C |
| | Node 3 (new) | 70.2 / 73.7 / 74.2 C | 59.1 to 59.4 C | 65.6 C | 62.5 / 66 / 68 C | 42.0 / 47.5 W | 2,515 MHz | **2,116 / 2,122 (30%)** | 51.9 / 66.0 C |
| **Arm 2** (60.2 m) | Node 1 (1 yr) | 80.8 / 82.2 / 83.7 C | 62.1 to 62.6 C | 70.5 C | 64.0 / 68 / 69 C | 39.9 / 54.0 W | 2,476 MHz | 5,199 / 5,376 (L4) | 56.9 / 68.0 C |
| | Node 2 (1 yr) | 79.4 / 80.7 / 81.9 C | 62.0 to 62.3 C | 70.3 C | 64.0 / 69 / 71 C | 40.0 / 53.8 W | 2,502 MHz | 5,212 / 5,235 (L4) | 57.9 / 67.0 C |
| | Node 3 (new) | 67.6 / 70.8 / 72.0 C | 57.8 to 58.4 C | 64.7 C | 60.0 / 64 / 68 C | 38.7 / 50.3 W | 2,535 MHz | 3,891 / 3,908 (L3) | 56.9 / 64.0 C |
| **Arm 3** (60.3 m) | Node 1 (1 yr) | **69.7 / 70.6 / 72.5 C** | 58.8 to 59.1 C | 65.0 C | **59.0 / 63 / 64 C** | **27.7 / 37.6 W** | 2,268 MHz | **4,369 / 4,382 (L3)** | 54.9 / 67.0 C |
| | Node 2 (1 yr) | **68.7 / 69.8 / 71.7 C** | 58.3 to 59.1 C | 64.2 C | **59.0 / 63 / 65 C** | **27.3 / 37.2 W** | 2,281 MHz | **4,411 / 4,424 (L3)** | 56.9 / 66.0 C |
| | Node 3 (new) | **61.4 / 61.9 / 62.4 C** | 55.1 to 55.7 C | 59.5 C | **56.0 / 59 / 60 C** | **25.8 / 34.0 W** | 2,281 MHz | **3,194 / 3,203 (L2)** | 53.9 / 60.0 C |

**What the controlled A/B proves unambiguously:**
1. **Why stock EC `3.13.7` breaks down on 24/7 clusters:** On Arm 1, Node 1 climbed from `49.7 C` (`0 s`) -> `74.1 C` (`30 s`, still 30% / `2,249 RPM`) -> `78.4 C` (`45 s`, stepped to 40% / `2,827 RPM`) -> `85.7 C` (`60 s`, still `2,826 RPM`) -> **`89.5 C` (`105 s`, STILL 40% / `2,844 RPM`)**. Stock EC `3.13.7` refused to escalate past 40% duty all the way to `89.5 C`.
2. **Pure SparkBreeze value (Arm 1 -> Arm 2):** On identical uncapped `3.9/3.0 GHz` clocks, SparkBreeze converted an immediate 1.8-minute thermal runaway into a flat, throttle-free 60-minute soak (`0` SW/HW thermal throttles, `0` EC errors, `0` KV preemptions, `136.9 tok/s`).
3. **Pure Clock-Cap value (Arm 2 -> Arm 3):** Adding optional `3,300/2,300 MHz` caps kept **98.0%** of decode throughput (`134.2` vs. `136.9 tok/s`, TTFT `3.30 s` vs. `3.26 s`) while slashing fleet GPU power **-31.9%** (`118.6 -> 80.8 W`, **+43.9% tokens/sec per GPU watt**), dropping CPU/SoC another **-10.7 to -11.1 C** on 1-year-old units (`-6.2 C` on new Node 3), dropping GPU die `-5 C`, and dropping blower speed by `~700 to 830 RPM`.
4. **TIM / hardware aging insight (`TS1P`/`TSOC` hotspot):** Across all three arms, `TS1P` (CPU Cluster 1 performance cores) and `TSOC` tracked 1:1 as the hottest die sensor. At identical per-node power draw, 1-year-old Nodes 1 & 2 ran **+11.8 to +13.2 C** warmer uncapped (`+7.3 to +8.3 C` capped) on `TSOC`/`TS1P` than brand-new Node 3, while `TS0E`/`0P`/`1E` differed by only `~3.4 to 4.8 C`.

---

## 2. GB10 Sensor Anatomy (CPU/SoC vs GPU)

On DGX Spark (`P4242`), Linux exposes **CPU/SoC** and **GPU** temperatures through two distinct paths:
- **7 ACPI thermal zones** (`/sys/class/thermal/thermal_zone0..6`):
  - `zone0` (`TSOC`): SoC package hotspot
  - `zone1` (`TS0E`) / `zone2` (`TS0P`): CPU Cluster 0 (Efficiency A725 / Performance X925)
  - `zone3` (`TS1E`) / `zone4` (`TS1P`): CPU Cluster 1 (Efficiency A725 / Performance X925)
  - `zone5` (`TGPU`): ACPI GPU thermal zone
  - `zone6` (`TUNC`): Uncore / interconnect fabric
- **Direct GPU die sensor:** `nvidia-smi` `temperature.gpu` (plus GPU graphics clock and power draw).
- **Secondary sensors:** NVMe (`hwmon`) and ConnectX `mlx5` (`hwmon`).

Below, **CPU/SoC** reports `max(thermal_zone0..6)` and **GPU** reports `nvidia-smi` `temperature.gpu`.

---

## 3. Pooled Multi-Run Full-Load Baseline & 19.7-Hour Continuous Soak

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/before-after-thermal-comparison-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="assets/before-after-thermal-comparison.png">
  <img alt="Before vs After Thermal Comparison" src="assets/before-after-thermal-comparison-dark.png">
</picture>

Aggregated across high-resolution active-load samples spanning multi-width (`C1/C2/C4/C6/C8`) TP3 workloads, comparing our prior continuous setup against `spark-ds41f` 1214 with stock EC `3.13.7` and with SparkBreeze `v0.5.1`:

| Regime | Node | Active Load | CPU/SoC (`acpitz`) med / p95 / max | GPU (`nvidia-smi`) med / p95 / max | Fan RPM med / max |
|---|---|---:|---:|---:|---:|
| **Prior TensorFold TP3 + Stock EC `3.13.7`** (capped `3,300/2,300`) | Node 1 | 456 samples | 72.9 / 82.3 / 87.1 C* | 65.0 / 71 / 76 C | 2,873 / 2,886 |
| | Node 2 | 463 samples | 71.4 / 76.9 / 81.2 C (90.5 C†) | 64.0 / 67 / 71 C | 2,909 / 2,923 |
| | Node 3 | 463 samples | 63.9 / 68.5 / 70.8 C | 59.0 / 63 / 66 C | 2,133 / 2,145 |
| **`spark-ds41f` 1214 + Stock EC `3.13.7`** (capped `3,300/2,300`) | Node 1 | 445 samples | 71.5 / 76.7 / 76.9 C | 61.0 / 65 / 68 C | 2,874 / 2,884 |
| | Node 2 | 449 samples | 69.8 / 74.8 / 75.8 C | 60.0 / 65 / 70 C | 2,916 / 2,931 |
| | Node 3 | 454 samples | 61.2 / 65.7 / 66.6 C | 56.0 / 59 / 63 C | 2,138 / 2,145 |
| **`spark-ds41f` 1214 + SparkBreeze `v0.5.1`** (19.7 h soak, ~179 min heavy load, `3,300/2,300`) | Node 1 | 1,072 samples | **69.0 / 70.9 / 73.5 C** (64m: 72.7 C) | **58.0 / 61 / 66 C** | **4,402 / 5,258‡** |
| | Node 2 | 1,073 samples | **67.9 / 70.9 / 72.5 C** (64m: 72.4 C) | **58.0 / 62 / 66 C** | **4,441 / 4,460** |
| | Node 3 | 1,073 samples | **60.6 / 60.9 / 61.9 C** (TSOC: 63.2 C) | **55.0 / 56 / 59 C** | **3,206 / 3,217** |

*\*Node 1 under the prior stack climbed past `84.1 C` in 76 s and hit the `87.1 C` thermal abort in 60 s.*
*†Node 2 reached `90.5 C` before thermal abort during an earlier 4-stream 128K context trial under stock EC `3.13.7`.*
*‡During 19.7 hours of continuous logging (7,085+ samples/node, `0` EC errors, `0` daemon restarts), Node 1 stayed in Level 3 (`970`) under sustained load; the EC briefly self-ramped to 5,258 RPM twice for ~15 s overnight before returning cleanly to 4,402 RPM. During the entire 64-minute 5-arm torture test below, no node exceeded Level 3 (`4,464 RPM`).*

### Explicit Per-Zone CPU Cluster vs. GPU Separation (19.7-Hour Continuous Soak)

Collected via `tools/telemetry_logger.py` (`10 s` interval, `7,085+` samples/node, ~179 minutes of active load where GPU util `>= 30%` or GPU power `>= 18 W`, `0` EC errors):

| Node | Span (h) | Active Load (min) | CPU Clusters (`TS0E/0P/1E/1P`) med / p95 / max | `TSOC` med / p95 / max | GPU Die (`nvidia-smi`) med / p95 / max | GPU Power med / max | EC Errors |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Node 1** | 19.7 | 178.7 | 69.0 / 70.9 / 73.5 C | 69.0 / 70.9 / 73.5 C | 58.0 / 61.0 / 66.0 C | 25.8 / 45.9 W | **0** |
| **Node 2** | 19.7 | 178.8 | 67.9 / 70.9 / 72.5 C | 67.9 / 71.0 / 72.5 C | 58.0 / 62.0 / 66.0 C | 25.5 / 45.1 W | **0** |
| **Node 3** | 19.7 | 178.8 | 60.6 / 60.9 / 61.9 C | 60.6 / 61.0 / 63.2 C | 55.0 / 56.0 / 59.0 C | 24.2 / 43.6 W | **0** |

### Honest Two-Factor Attribution

- **Engine efficiency (`TensorFold -> vLLM 0.35 + TileLang`):** Contributed roughly half the overall drop (`~4 to 10 C` off peaks, lowering sustained GPU draw from ~41 W down to ~26 W while increasing multi-stream throughput).
- **SparkBreeze `v0.5.1` cooling (`Stock EC 3.13.7 -> 5-step gradual curve`):** Contributed the other half (`~4 to 6 C` extra drop on sustained `p95` and peaks on identical `1214` workloads, `4.6x` faster cooldowns, and clamping all 3 nodes to a dead-flat `<= 72.7 C` ceiling across 64+ nonstop minutes up to 8/8 full saturation).

---

## 4. 64-Minute Continuous Multi-Stream Stress Test (`C=2` through `8/8` Saturation)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/soak-64m-timeseries-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="assets/soak-64m-timeseries.png">
  <img alt="64-Minute Continuous Multi-Stream TP3 Soak" src="assets/soak-64m-timeseries-dark.png">
</picture>

Real-world 64-minute nonstop multi-stream coding-agent / PR-review workload spanning 5 sequential concurrency arms alongside a live 30-second interactive user probe (`469` completed LLM turns, `90` interactive probes, per-stream contexts up to **`124,634` tokens**, `22.8%` peak KV pool utilization, `0` preemptions, `12.8 to 15.0 GiB` continuously free RAM per node, `spark-fan.service` + `spark-clock-caps.service`):

| Concurrency Arm | Duration | Steady Gen (Peak 15 s) | Turns / min | Interactive TTFT (med / p95) | CPU/SoC Avg (N1 / N2 / N3) | CPU/SoC Max (N1 / N2 / N3) | GPU Max (N1 / N2 / N3) | Fan Max RPM (N1 / N2 / N3) | Max Level | EC Errors |
|---|---:|---:|---:|---:|---|---|---|---|:---:|---:|
| **`C=2` (`T=1.0`)** | 419 s | 96.7 (123.4) tok/s | 6.32 | 0.63 / 0.91 s | 70.2 / 70.4 / 60.0 C | 72.5 / 72.4 / 60.7 C | 63 / 66 / 57 C | 4,405 / 4,434 / 3,201 | L3/L3/L2 | **0** |
| **`C=4` (`T=1.0`)** | 1,632 s | 135.8 (164.6) tok/s | 7.57 | 0.68 / 1.19 s | 69.8 / 68.9 / 60.8 C | **72.7** / 72.0 / 61.8 C | 64 / 65 / 59 C | 4,405 / 4,464 / 3,203 | L3/L3/L2 | **0** |
| **`C=6` (`T=1.0`)** | 702 s | 149.6 (176.9) tok/s | 9.94 | 0.74 / 1.35 s | 70.0 / 69.1 / 60.8 C | 72.4 / 72.1 / 61.6 C | 64 / 65 / 58 C | 4,402 / 4,441 / 3,208 | L3/L3/L2 | **0** |
| **`C=6` (`T=0.6`)** | 484 s | **149.3 (196.6)** tok/s | **12.00** | 0.89 / 1.38 s | 69.7 / 69.5 / 60.7 C | 72.5 / 71.7 / 61.3 C | 64 / 65 / 58 C | 4,402 / 4,437 / 3,201 | L3/L3/L2 | **0** |
| **`C=8` (`T=1.0`, full sat)** | 591 s | 134.3 (197.9) tok/s | 9.55 | 2.44 / 16.34 s | 69.6 / 68.9 / 60.9 C | 72.2 / 71.8 / **61.9 C** | 64 / 64 / 58 C | 4,405 / 4,441 / 3,203 | L3/L3/L2 | **0** |

**Peripheral temperatures across all 5 arms:**
- **ConnectX-7 200GbE (`mlx5`) peak:** `66 to 67 C` (Nodes 1 & 2), `59 to 60 C` (Node 3).
- **NVMe peak:** `51.9 C` (Node 1), `53.9 C` (Node 2), `49.9 C` (Node 3).
- **GPU power:** `26.8 to 29.7 W` avg (Nodes 1 & 2) and `25.0 to 27.3 W` avg (Node 3), brief prefill spikes `33.2 to 42.9 W`.

---

## 5. Three-Way Comparison: Stock Fan vs Uncapped + SparkBreeze vs Efficiency-Capped + SparkBreeze

**Decode benchmark (`ceiling-c148`):** 8 diverse technical prompts, `temperature=0.0`, `max_tokens=512`, `C1/C4/C8`, 2 repetitions per width on both `deepseek-v4.1-flash` and `deepseek-v4.1-flash-lite` (thinking off), run back-to-back continuously while sampling ACPI thermal zones, GPU temp/clock/power, hwmon RPMs, and `/run/spark-fan/status.json` every 0.8 s across all 3 nodes.

| Metric | 1. Capped (`3,300/2,300 MHz`) + Stock EC 3.13.7 | 2. Uncapped (`3,900/3,003 MHz`) + SparkBreeze | **3. Capped (`3,300/2,300 MHz`) + SparkBreeze** |
|---|---:|---:|---:|
| **`flash` C1 / C4 / C8 decode (tok/s)** | 92.8 / 143.4 / 191.7 | 94.8 / 146.3 / 194.6 | **84.8* / 144.2 / 192.5** |
| **`flash-lite` C1 / C4 / C8 decode (tok/s)** | 96.3 / 186.4 / 250.5 | 101.8 / 194.4 / 256.3 | **100.4 / 193.5 / 260.2** |
| **Node 1 CPU/SoC (`acpitz`, med / max)** | 72.1 / 76.9 C† | 79.8 / 80.6 C | **68.8 / 71.7 C** |
| **Node 1 GPU (`nvidia-smi`, med / max)** | 62.0 / 68 C† | 62.0 / 63 C | **58.0 / 61 C** |
| **Node 1 Fan RPM (med / max, level)** | 2,874 / 2,884 RPM | 5,267 / 5,291 RPM (L4, 100%) | **3,550 / 3,562 RPM (L2, 54%)** |
| **Node 1 GPU Clock (med / max)** | 2,275 / 2,288 MHz† | 2,496 / 2,496 MHz | **2,268 / 2,281 MHz** |
| **Node 1 GPU Power (med / max)** | 26.6 / 50.6 W† | 37.8 / 40.1 W | **25.7 / 27.5 W** |
| **Node 2 CPU/SoC (`acpitz`, med / max)** | 70.7 / 75.8 C† | 78.8 / 80.1 C | **67.6 / 69.7 C** |
| **Node 2 GPU (`nvidia-smi`, med / max)** | 61.0 / 70 C† | 63.0 / 65 C | **58.0 / 60 C** |
| **Node 2 Fan RPM (med / max, level)** | 2,918 / 2,931 RPM | 4,464 / 5,291 RPM (L4, 100%) | **3,594 / 3,607 RPM (L2, 54%)** |
| **Node 2 GPU Clock (med / max)** | 2,281 / 2,281 MHz† | 2,502 / 2,528 MHz | **2,281 / 2,281 MHz** |
| **Node 2 GPU Power (med / max)** | 25.6 / 49.5 W† | 38.1 / 40.3 W | **25.4 / 27.2 W** |
| **Node 3 CPU/SoC (`acpitz`, med / max)** | 61.8 / 66.6 C† | 67.4 / 68.7 C | **58.8 / 59.7 C** |
| **Node 3 GPU (`nvidia-smi`, med / max)** | 56.0 / 63 C† | 59.0 / 61 C | **54.0 / 54 C** |
| **Node 3 Fan RPM (med / max, level)** | 2,139 / 2,145 RPM | 3,218 / 3,225 RPM (L2, 54%) | **3,210 / 3,215 RPM (L2, 54%)** |
| **Node 3 GPU Clock (med / max)** | 2,281 / 2,288 MHz† | 2,535 / 2,541 MHz | **2,288 / 2,288 MHz** |
| **Node 3 GPU Power (med / max)** | 23.9 / 44.4 W† | 36.6 / 38.5 W | **23.9 / 25.8 W** |
| **NVMe Max Temp (all 3 nodes)** | N/A | 49.9 to 52.9 C | **47.9 to 50.9 C** |
| **ConnectX (`mlx5`) Max Temp (all 3)** | N/A | 61.0 to 67.0 C | **58.0 to 67.0 C** |
| **SparkBreeze EC Errors** | N/A | **0** | **0** |

*\*`flash` C1 2-rep mean reflects normal speculative draft acceptance variance across short 512-token single-stream runs; C4 and C8 aggregate decode held within ~1% of uncapped.*
*†Stock-fan thermal/power baseline columns come from the matched multi-file long-context run (`5.8K to 39.1K` prompts, C1/C2/C4/C8) on the exact same model and caps, where peak GPU power also reflects 39K cold prefill bursts.*

---

## 6. Long-Context Multi-File Sweep (`5.8K to 39.1K` Prompts, C1/C2/C4/C8)

Matched 32-request sweep (8 multi-file prompts totaling 138,112 prompt tokens per width, 0% cold prefix cache at C1):

- **Cold 39,139-token prefill TTFT:** `6.254 s` (capped `3,300/2,300 MHz`) vs `6.090 s` (uncapped `3,900/3,003 MHz`), a **-2.6%** reduction.
- **Median per-stream decode (C1 / C2 / C4 / C8):** `81.9 / 53.5 / 35.8 / 29.2 tok/s` (capped) vs `83.0 / 56.3 / 36.8 / 29.9 tok/s` (uncapped), **+1.4% to +5.3%**.
- **GPU power under uncapped multi-file load:** median jumped **+39% to +48%** (`26.6 -> 37.0 W` Node 1, `25.6 -> 37.0 W` Node 2, `23.9 -> 35.4 W` Node 3; peaks `50.6 -> 67.8 W`, `49.5 -> 69.0 W`, `44.4 -> 62.3 W`).
- **Inter-wave cooldown time (returning below 59 C between waves):** dropped from **186 drain samples (~112 s)** under stock EC `3.13.7` to **40 drain samples (~24 s)** under SparkBreeze, a **4.6x speedup**.

---

## 7. Key Takeaways for 24/7 GB10 Operators

1. **GB10 MoE decode is memory-bandwidth bound (~273 GB/s LPDDR5X):** Even completely unlocked (`nvidia-smi -rgc`), sustained TP3 GPU clocks only reached `~2,500 to 2,554 MHz` (+9.6% above `2,300 MHz`), yielding only +1.5% to +2.2% extra C8 decode on `flash` while burning +39% to +48% more GPU power.
2. **Pairing `3,300 / 2,300 MHz` caps with SparkBreeze's 5-step fan curve hits the longevity sweet spot:** Every unit holds ~99% of uncapped C4/C8 throughput while staying locked in Level 2 (`3,210 to 3,607 RPM`, 54% duty), 9 to 11 C cooler than uncapped, and avoiding continuous 100% (`5,291 RPM`) fan wear.
3. **Unit aging (1 yr vs. brand new) and rack clearance matter:** Across every single test configuration at identical wattage, 1-year-old Nodes 1 and 2 ran **7.3 to 13.2 C hotter** on `TSOC`/`TS1P` than brand-new Node 3. Follow NVIDIA's published clearance guidance (`2 cm` sides, `10 cm` front, `40 cm` rear) closely in multi-Spark racks, and expect thermal headroom on stock EC `3.13.7` to narrow over 12 months of 24/7 load.
4. **Driver stability:** Across >100,000 live EC transactions spanning 19.7h continuous logging, the 64-minute 5-arm torture test, and the 2+ hour 3-arm controlled A/B (including full uncapped TP3 burst loads), `dgx_spark_fan` logged `last_error=0`, `restore_error=0`, `skipped=0`, cleanly absorbing occasional transient `rpc_busy` / `readback_conflict` events via bounded retries.
