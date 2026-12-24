#!/usr/bin/env bash
set -euo pipefail

# Build a deterministic, SHA-256-verified SparkBreeze tarball and stage it on one or more
# remote DGX Spark nodes over SSH. Does NOT invoke sudo or reboot any remote node.
#
# Usage:
#   ./scripts/deploy-fleet.sh user@spark1 user@spark2 [user@spark3 ...]
#   ./scripts/deploy-fleet.sh -f hosts.txt
#
# Optional: pass SSH jump/config aliases defined in ~/.ssh/config directly as targets.

VER="1.0.0"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
TARBALL="${ROOT_DIR}/sparkbreeze-v${VER}.tar.gz"
REMOTE_DIR="sparkbreeze-v${VER}"

TARGETS=()
if [[ "${1:-}" == "-f" ]]; then
  if [[ -z "${2:-}" || ! -f "${2}" ]]; then
    echo "Usage: $0 -f <hosts-file> | <ssh-target> [<ssh-target> ...]" >&2
    exit 1
  fi
  while IFS= read -r line; do
    line="${line%%#*}"
    line="$(echo "${line}" | xargs)"
    [[ -n "${line}" ]] && TARGETS+=("${line}")
  done < "${2}"
else
  TARGETS=("$@")
fi

if [[ "${#TARGETS[@]}" -eq 0 ]]; then
  echo "Usage: $0 -f <hosts-file> | <ssh-target> [<ssh-target> ...]" >&2
  exit 1
fi

echo "=== Building clean SparkBreeze v${VER} tarball ==="
COPYFILE_DISABLE=1 tar -czf "${TARBALL}" \
  --exclude='__pycache__' \
  --exclude='*.pyc' \
  --exclude='*.ko' \
  --exclude='*.mod*' \
  --exclude='*.o' \
  --exclude='.DS_Store' \
  -C "${ROOT_DIR}" \
  LICENSE README.md ACKNOWLEDGMENTS.md kernel daemon systemd scripts tests docs examples tools

if command -v shasum >/dev/null 2>&1; then
  LOCAL_SHA=$(shasum -a 256 "${TARBALL}" | awk '{print $1}')
else
  LOCAL_SHA=$(sha256sum "${TARBALL}" | awk '{print $1}')
fi
echo "Tarball: ${TARBALL} (sha256=${LOCAL_SHA})"

for host in "${TARGETS[@]}"; do
  echo ""
  echo "=== Staging on ${host} ==="
  scp -q -o BatchMode=yes "${TARBALL}" "${host}:~/sparkbreeze-v${VER}.tar.gz"
  ssh -o BatchMode=yes "${host}" "
    set -euo pipefail
    got=\$(sha256sum ~/sparkbreeze-v${VER}.tar.gz | awk '{print \$1}')
    if [[ \"\${got}\" != \"${LOCAL_SHA}\" ]]; then
      echo 'ERROR: SHA-256 mismatch!' >&2
      exit 1
    fi
    rm -rf ~/${REMOTE_DIR}
    mkdir -p ~/${REMOTE_DIR}
    tar -xzf ~/sparkbreeze-v${VER}.tar.gz -C ~/${REMOTE_DIR}
    chmod +x ~/${REMOTE_DIR}/scripts/*.sh ~/${REMOTE_DIR}/daemon/*.py
    python3 ~/${REMOTE_DIR}/tests/test_daemon.py
    echo \"STAGED_OK host=\$(hostname) dir=~/${REMOTE_DIR}\"
  "
done

echo ""
echo "=== All ${#TARGETS[@]} node(s) staged & unit-tested ==="
echo "Next on each node: sudo ~/${REMOTE_DIR}/scripts/bootstrap-node.sh"
