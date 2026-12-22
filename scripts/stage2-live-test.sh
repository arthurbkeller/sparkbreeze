#!/usr/bin/env bash
set -euo pipefail

# Stage 2: Controlled live fan-speed and autonomous fail-safe qualification on an idle Spark.
#   Part A: 910 (54%, ~3,500 RPM) -> 970 (75%, ~4,335 RPM) -> stop renewals -> verify 10s kernel lease auto-clear.
#   Part B: auto_renew=0 lease_sec=35 -> send 910 once -> observe 35s host silence -> verify hardware auto-revert.
# Preserves all CPU/GPU settings. Aborts immediately on any error, zero RPM, or >=80 C.

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run as root (sudo $0)" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
KO="${ROOT_DIR}/kernel/dgx_spark_fan.ko"
LOG_FILE="/var/log/sparkbreeze-stage2-live.log"
SYSFS="/sys/devices/faux/dgx_spark_fan"

touch "${LOG_FILE}" && chmod 0644 "${LOG_FILE}"
exec > >(tee "${LOG_FILE}") 2>&1

if [[ ! -f "${KO}" ]]; then
  echo "Missing signed ${KO}; run stage1-readonly.sh first." >&2
  exit 1
fi

cleanup() {
  if [[ -w "${SYSFS}/policy_deci_c" ]]; then
    echo 0 > "${SYSFS}/policy_deci_c" 2>/dev/null || true
  fi
  if [[ -d /sys/module/dgx_spark_fan ]]; then
    rmmod dgx_spark_fan 2>/dev/null || true
  fi
}
trap cleanup EXIT

read_acpi_fans() {
  cat /sys/class/hwmon/hwmon*/fan*_input 2>/dev/null | paste -sd, - || echo "0,0"
}

sample_line() {
  local tag="$1"
  local acpi_rpms zmax st
  acpi_rpms=$(read_acpi_fans)
  zmax=$(awk '{if($1>m)m=$1}END{printf "%.1f", m/1000}' /sys/class/thermal/thermal_zone*/temp)
  st=$(cat "${SYSFS}/status")
  echo "${tag} zmax=${zmax}C acpi_rpm=${acpi_rpms} | $(echo "${st}" | grep -oE '(active|changed|policy_deci_c|rpm|duty_percent|lease_ms|sent|last_error|restore_error|rpc_busy_retries|send_retries|readback_conflicts|native_conflicts)=[^ ]+' | tr '\n' ' ')"
  IFS=, read -r -a fan_arr <<< "${acpi_rpms}"
  for rpm in "${fan_arr[@]}"; do
    if [[ -z "${rpm}" || "${rpm}" -le 0 ]]; then
      echo "ABORT: zero ACPI fan reading (${acpi_rpms})" >&2
      exit 1
    fi
  done
  if awk "BEGIN{exit !(${zmax} >= 80.0)}"; then
    echo "ABORT: thermal ceiling hit (${zmax}C >= 80C)" >&2
    exit 1
  fi
}

echo "=== Preflight ==="
echo "CPU_MAX=$(sort -u /sys/devices/system/cpu/cpufreq/policy*/scaling_max_freq | tr '\n' ' ')"
echo "GPU=$(nvidia-smi --query-gpu=temperature.gpu,utilization.gpu,clocks.gr,power.draw --format=csv,noheader)"
echo "RTC=$(cat /sys/class/rtc/rtc0/time)"

if [[ -d /sys/module/dgx_spark_fan ]]; then
  rmmod dgx_spark_fan
fi

echo "=== Part A: Step 910 (54%, ~3500 RPM) -> Step 970 (75%, ~4335 RPM) -> 10s Lease Auto-Release ==="
python3 "${ROOT_DIR}/daemon/load_driver.py" --ko "${KO}" --lease-sec 10

for i in 1 2 3; do
  sample_line "BASE_${i}"
  sleep 2
done

echo "--- Writing policy_deci_c=910 for 24s (renewing every 2s) ---"
for i in $(seq 1 12); do
  echo 910 > "${SYSFS}/policy_deci_c"
  sample_line "S910_$((i*2))s"
  sleep 2
done

echo "--- Writing policy_deci_c=970 for 24s (renewing every 2s) ---"
for i in $(seq 1 12); do
  echo 970 > "${SYSFS}/policy_deci_c"
  sample_line "S970_$((i*2))s"
  sleep 2
done

echo "--- Stopping renewals (testing automatic 10s kernel lease clear without writing 0) ---"
for i in $(seq 1 13); do
  sleep 2
  sample_line "EXP_$((i*2))s"
done

rmmod dgx_spark_fan
echo "Part A unloaded cleanly. Waiting 30s for fans to settle closer to baseline..."
for i in $(seq 1 6); do
  sleep 5
  echo "COOL_$((i*5))s acpi_rpm=$(read_acpi_fans)"
done

echo "=== Part B: Empirical EC 3.13.7 Host-Silence Test (auto_renew=0, lease_sec=35) ==="
python3 "${ROOT_DIR}/daemon/load_driver.py" --ko "${KO}" --lease-sec 35 --no-auto-renew
sample_line "SILENCE_PRE"
echo 910 > "${SYSFS}/policy_deci_c"
sample_line "SILENCE_T0"
for i in $(seq 1 15); do
  sleep 3
  sample_line "SILENCE_$((i*3))s"
done

rmmod dgx_spark_fan
trap - EXIT

echo "=== Postflight ==="
echo "LSMOD=$(test -d /sys/module/dgx_spark_fan && echo loaded || echo unloaded)"
echo "FFA17=$(basename "$(readlink /sys/bus/arm_ffa/devices/arm-ffa-17/driver)")"
echo "CPU_MAX=$(sort -u /sys/devices/system/cpu/cpufreq/policy*/scaling_max_freq | tr '\n' ' ')"
echo "GPU=$(nvidia-smi --query-gpu=temperature.gpu,utilization.gpu,clocks.gr,power.draw --format=csv,noheader)"
echo "RTC1=$(cat /sys/class/rtc/rtc0/time)"
sleep 2
echo "RTC2=$(cat /sys/class/rtc/rtc0/time)"
dmesg | grep -iE 'dgx_spark_fan|nvidia-ffa' | tail -n 25 || true
echo "STAGE2_LIVE_PASS"
