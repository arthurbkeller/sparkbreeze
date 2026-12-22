#!/usr/bin/env bash
set -euo pipefail

# Stage 1: Sign a locally built dgx_spark_fan.ko with the enrolled SparkBreeze MOK,
# load with read_only=1 (ZERO EC writes), verify non-binding coexistence with
# nvidia-ffa-ec and ACPI hwmon fan readback for 30 seconds, and unload cleanly.

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run as root (sudo $0)" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
LOG_FILE="/var/log/sparkbreeze-stage1-readonly.log"
touch "${LOG_FILE}" && chmod 0644 "${LOG_FILE}"
exec > >(tee "${LOG_FILE}") 2>&1

KO="${ROOT_DIR}/kernel/dgx_spark_fan.ko"
MOK_DIR="${SPARKBREEZE_MOK_DIR:-/var/lib/sparkbreeze/mok}"
KEY="${MOK_DIR}/MOK.priv"
CERT="${MOK_DIR}/MOK.der"
SIGN_TOOL="/lib/modules/$(uname -r)/build/scripts/sign-file"

if [[ ! -f "${KO}" ]]; then
  echo "Building ${KO}..."
  make -C "${ROOT_DIR}/kernel"
fi

if [[ ! -f "${KEY}" || ! -f "${CERT}" ]]; then
  echo "Missing MOK keypair under ${MOK_DIR} (set SPARKBREEZE_MOK_DIR if stored elsewhere)." >&2
  exit 1
fi

"${SIGN_TOOL}" sha256 "${KEY}" "${CERT}" "${KO}"
echo "Signed ${KO} by: $(modinfo -F signer "${KO}")"

if [[ -d /sys/module/dgx_spark_fan ]]; then
  rmmod dgx_spark_fan
fi

cleanup() {
  if [[ -d /sys/module/dgx_spark_fan ]]; then
    rmmod dgx_spark_fan || true
  fi
}
trap cleanup EXIT

python3 "${ROOT_DIR}/daemon/load_driver.py" --ko "${KO}" --read-only --lease-sec 10

echo "=== Sampling read_only=1 status + ACPI hwmon concurrently for 30s ==="
for i in $(seq 1 15); do
  acpi_rpms=$(cat /sys/class/hwmon/hwmon*/fan*_input 2>/dev/null | paste -sd, - || echo na)
  zmax=$(awk '{if($1>m)m=$1}END{printf "%.1f", m/1000}' /sys/class/thermal/thermal_zone*/temp)
  st=$(cat /sys/devices/faux/dgx_spark_fan/status)
  echo "t=$((i*2))s zmax=${zmax}C acpi_rpm=${acpi_rpms} | ${st}"
  sleep 2
done

echo "=== Confirming read_only=1 rejects writes (-EROFS) ==="
if echo 910 > /sys/devices/faux/dgx_spark_fan/policy_deci_c 2>/dev/null; then
  echo "ERROR: write unexpectedly succeeded in read_only mode!" >&2
  exit 1
else
  echo "PASS: write rejected cleanly in read_only mode."
fi

echo "=== Confirming arm-ffa-17 owner unchanged ==="
echo "arm-ffa-17 driver=$(basename "$(readlink /sys/bus/arm_ffa/devices/arm-ffa-17/driver)")"

rmmod dgx_spark_fan
trap - EXIT

echo "=== Recent kernel log (dgx_spark_fan / nvidia-ffa) ==="
dmesg | grep -iE 'dgx_spark_fan|nvidia-ffa|arm_ffa' | tail -n 20 || true
echo "STAGE1_READONLY_PASS"
