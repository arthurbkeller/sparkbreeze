#!/usr/bin/env bash
set -euo pipefail

# Reset DGX Spark CPU/GPU clock caps back to hardware defaults without reboot.

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run as root (sudo $0)" >&2
  exit 1
fi

for p in /sys/devices/system/cpu/cpufreq/policy*; do
  cat "${p}/cpuinfo_max_freq" > "${p}/scaling_max_freq"
done

nvidia-smi -rgc

echo "Restored CPU scaling_max_freq values:"
sort -u /sys/devices/system/cpu/cpufreq/policy*/scaling_max_freq
echo "Verified GPU state:"
nvidia-smi --query-gpu=temperature.gpu,clocks.gr,clocks.max.gr,power.draw --format=csv,noheader
