#!/usr/bin/env bash
set -euo pipefail

# OPTIONAL AND STRICTLY DECOUPLED FROM SPARKBREEZE FAN CONTROL.
#
# Sets DGX Spark GB10 efficiency frequency caps observed to retain ~99% of C4/C8 TP3
# LLM decode throughput while cutting sustained power ~32-35% and SoC temperatures ~9-11 C:
#   - 10 performance CPU cores (hwmax 3900000 kHz) capped to 3300000 kHz
#   - 10 efficiency CPU cores kept at 2808000 kHz
#   - GPU graphics clock locked to 300..2300 MHz
#
# Reversible immediately via:
#   for p in /sys/devices/system/cpu/cpufreq/policy*; do cat "$p/cpuinfo_max_freq" > "$p/scaling_max_freq"; done
#   nvidia-smi -rgc

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run as root (sudo $0)" >&2
  exit 1
fi

for p in /sys/devices/system/cpu/cpufreq/policy*; do
  hwmax=$(cat "${p}/cpuinfo_max_freq")
  echo performance > "${p}/scaling_governor"
  if [[ "${hwmax}" -gt 3300000 ]]; then
    echo 3300000 > "${p}/scaling_max_freq"
  fi
done

nvidia-smi -lgc 300,2300

echo "Verified CPU scaling_max_freq values:"
sort -u /sys/devices/system/cpu/cpufreq/policy*/scaling_max_freq
echo "Verified GPU state:"
nvidia-smi --query-gpu=temperature.gpu,clocks.gr,clocks.max.gr,power.draw --format=csv,noheader
