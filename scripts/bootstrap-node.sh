#!/usr/bin/env bash
set -euo pipefail

# SparkBreeze one-shot idempotent installer for NVIDIA DGX Spark (P4242, kernel 7.0.0-1025+, EC 3.13.7):
#   - Validates running kernel headers, MOK keypair consistency, and package files BEFORE
#     stopping any running service.
#   - Auto-installs dkms if absent.
#   - Builds, signs, and verifies dgx-spark-fan/0.5.1 via DKMS BEFORE reboot.
#   - Installs daemon, loader, and systemd units.
#   - If MOK is already enrolled: activates services immediately and verifies active units
#     plus a healthy /run/spark-fan/status.json.
#   - If MOK is NOT yet enrolled: sets a 60s MokManager timeout, queues mokutil --import,
#     verifies the exact SHA-1 fingerprint in MokNew, enables systemd units for post-MOK boot,
#     and optionally prompts before rebooting (skip with --no-reboot).
#
# Never modifies CPU frequency caps, GPU clock locks, or ACPI fan cooling states.

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run as root (sudo $0 [--no-reboot])" >&2
  exit 1
fi

NO_REBOOT=0
if [[ "${1:-}" == "--no-reboot" ]]; then
  NO_REBOOT=1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
LOG_FILE="/var/log/sparkbreeze-bootstrap.log"
touch "${LOG_FILE}" && chmod 0644 "${LOG_FILE}"
exec > >(tee -a "${LOG_FILE}") 2>&1

PKG="dgx-spark-fan"
VER="0.5.1"
KVER="$(uname -r)"
SRC_DIR="/usr/src/${PKG}-${VER}"
LIB_DIR="/usr/local/lib/spark-fan"
MOK_DIR="/var/lib/sparkbreeze/mok"
KEY="${MOK_DIR}/MOK.priv"
CERT="${MOK_DIR}/MOK.der"
DKMS_DROPIN="/etc/dkms/framework.conf.d/sparkbreeze-sign.conf"

echo "=== [$(date -Is)] SparkBreeze bootstrap (${PKG}/${VER}) on $(hostname) (${KVER}) ==="

# 1. Preflight checks BEFORE touching any live service or DKMS state
if [[ ! -d "/lib/modules/${KVER}/build" ]]; then
  echo "ERROR: Missing kernel headers at /lib/modules/${KVER}/build" >&2
  exit 1
fi
for req in kernel/dgx_spark_fan.c kernel/Makefile kernel/dkms.conf \
           daemon/load_driver.py daemon/spark_fan_daemon.py \
           systemd/spark-fan-module.service systemd/spark-fan.service; do
  if [[ ! -f "${ROOT_DIR}/${req}" ]]; then
    echo "ERROR: Missing package file ${ROOT_DIR}/${req}" >&2
    exit 1
  fi
done

if ! command -v dkms >/dev/null 2>&1; then
  echo "Installing dkms..."
  DEBIAN_FRONTEND=noninteractive apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq dkms
fi

# 2. Strict MOK keypair setup / verification (fail loudly on half-present or mismatched pair)
install -d -m 0700 "${MOK_DIR}"
if [[ -f "${KEY}" && ! -f "${CERT}" ]] || [[ ! -f "${KEY}" && -f "${CERT}" ]]; then
  echo "ERROR: Partial MOK keypair found in ${MOK_DIR}; refusing to overwrite." >&2
  exit 1
fi
if [[ ! -f "${KEY}" && ! -f "${CERT}" ]]; then
  echo "Generating local SparkBreeze MOK keypair in ${MOK_DIR}..."
  openssl req -new -x509 -newkey rsa:2048 -nodes \
    -keyout "${KEY}" \
    -outform DER -out "${CERT}" \
    -days 3650 \
    -subj "/CN=SparkBreeze Module Signing ($(hostname))/" \
    -addext "extendedKeyUsage=codeSigning"
  chmod 0600 "${KEY}"
  chmod 0644 "${CERT}"
else
  echo "Reusing existing MOK keypair in ${MOK_DIR}."
  pub_key=$(openssl pkey -in "${KEY}" -pubout 2>/dev/null)
  pub_cert=$(openssl x509 -inform DER -in "${CERT}" -pubkey -noout 2>/dev/null)
  if [[ "${pub_key}" != "${pub_cert}" ]]; then
    echo "ERROR: ${KEY} and ${CERT} do not match!" >&2
    exit 1
  fi
fi

CERT_FP=$(openssl x509 -inform DER -in "${CERT}" -noout -fingerprint -sha1 | cut -d= -f2)
CERT_CN=$(openssl x509 -inform DER -in "${CERT}" -noout -subject -nameopt RFC2253 | sed 's/^subject=//')
echo "MOK subject: ${CERT_CN} (SHA-1: ${CERT_FP})"

install -d -m 0755 /etc/dkms/framework.conf.d
cat > "${DKMS_DROPIN}" <<EOF
mok_signing_key="${KEY}"
mok_certificate="${CERT}"
EOF
chmod 0644 "${DKMS_DROPIN}"

# 3. Build & sign new DKMS version for running kernel BEFORE stopping active service
dkms_existing=$(dkms status "${PKG}/${VER}" 2>/dev/null || true)
if [[ -n "${dkms_existing}" ]]; then
  dkms remove "${PKG}/${VER}" -k "${KVER}" || true
  dkms remove "${PKG}/${VER}" --all || true
fi
rm -rf "${SRC_DIR}"
install -d -m 0755 "${SRC_DIR}"
install -m 0644 "${ROOT_DIR}/kernel/dgx_spark_fan.c" "${SRC_DIR}/"
install -m 0644 "${ROOT_DIR}/kernel/Makefile" "${SRC_DIR}/"
install -m 0644 "${ROOT_DIR}/kernel/dkms.conf" "${SRC_DIR}/"

dkms add "${PKG}/${VER}"
dkms build "${PKG}/${VER}" -k "${KVER}"

# Stop running services only right before installing the newly built module & daemon
systemctl stop spark-fan.service spark-fan-module.service 2>/dev/null || true
if [[ -d /sys/module/dgx_spark_fan ]]; then
  rmmod dgx_spark_fan
fi

dkms install "${PKG}/${VER}" -k "${KVER}" --force
MOD_PATH=$(modinfo -k "${KVER}" -n dgx_spark_fan)
SIGNER=$(modinfo -F signer "${MOD_PATH}")
echo "Installed module: ${MOD_PATH}"
echo "Signed by: ${SIGNER}"
if [[ -z "${SIGNER}" || "${CERT_CN}" != *"${SIGNER}"* ]]; then
  echo "ERROR: Module signer '${SIGNER}' does not match MOK subject '${CERT_CN}'" >&2
  exit 1
fi

# 4. Install daemon, loader, and systemd units
install -d -m 0755 "${LIB_DIR}"
install -m 0755 "${ROOT_DIR}/daemon/load_driver.py" "${LIB_DIR}/"
install -m 0755 "${ROOT_DIR}/daemon/spark_fan_daemon.py" "${LIB_DIR}/"
install -m 0644 "${ROOT_DIR}/systemd/spark-fan-module.service" /etc/systemd/system/
install -m 0644 "${ROOT_DIR}/systemd/spark-fan.service" /etc/systemd/system/
systemctl daemon-reload

# 5. Activate immediately if MOK is enrolled; otherwise queue exact MOK and stage services
enrolled_out=$(mokutil --list-enrolled 2>&1 || true)
if [[ "${enrolled_out,,}" == *"${CERT_FP,,}"* ]]; then
  echo "MOK (SHA-1 ${CERT_FP}) is enrolled on $(hostname). Starting fan services..."
  systemctl enable --now spark-fan-module.service spark-fan.service
  sleep 4
  systemctl is-active --quiet spark-fan-module.service
  systemctl is-active --quiet spark-fan.service
  if [[ ! -r /run/spark-fan/status.json ]]; then
    echo "ERROR: /run/spark-fan/status.json missing after startup" >&2
    exit 1
  fi
  cat /run/spark-fan/status.json
  echo "BOOTSTRAP_LIVE_PASS"
else
  mokutil --timeout 60
  queued_out=$(mokutil --list-new 2>&1 || true)
  if [[ "${queued_out,,}" != *"${CERT_FP,,}"* ]]; then
    echo "Set a one-time MOK password (8 to 16 characters, entered twice) for the blue UEFI screen on $(hostname):" >/dev/tty
    mokutil --import "${CERT}" </dev/tty >/dev/tty 2>&1
    queued_out=$(mokutil --list-new 2>&1 || true)
    if [[ "${queued_out,,}" != *"${CERT_FP,,}"* ]]; then
      echo "ERROR: Expected MOK fingerprint ${CERT_FP} not found in mokutil --list-new" >&2
      exit 1
    fi
  else
    echo "MOK fingerprint ${CERT_FP} is already queued in UEFI MokNew."
  fi
  systemctl enable spark-fan-module.service spark-fan.service
  echo "BOOTSTRAP_MOK_STAGED"
  echo ""
  echo "IMPORTANT (P4242 / BIOS 5.36_0ACUM028 / EC 3.13.7):"
  echo "  After enrolling the MOK at the blue UEFI screen, the warm reboot out of Shim MokManager"
  echo "  can latch the EC (rtc0 I/O error, 0 RPM). If that happens, run 'sudo poweroff', unplug"
  echo "  AC power for 60 seconds, then power back on. SparkBreeze will auto-start cleanly on cold boot."
  echo "  See docs/MOKMANAGER-EC-LATCH.md for details."
  if [[ "${NO_REBOOT}" -eq 1 ]]; then
    echo "Skipping reboot (--no-reboot). Ready for monitor+keyboard reboot whenever you are."
    exit 0
  fi
  echo ""
  echo "Attach HDMI monitor + USB-C keyboard to $(hostname), then press ENTER to reboot into MOK enrollment (or Ctrl-C to reboot later)."
  read -r _
  reboot
fi
