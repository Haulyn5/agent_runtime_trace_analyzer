#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_DIR="${ROOT_DIR}/.venv"
PYTHON_BIN="${PYTHON_BIN:-python}"
PIP_INDEX_URL="${PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"

cd "${ROOT_DIR}"

if [ ! -d "${ROOT_DIR}/nanobot" ]; then
  cat >&2 <<'EOF'
Missing local nanobot checkout.

ARTA's nanobot integration expects HKUDS/nanobot to be cloned at ./nanobot.
Run this from the repository root:

  git clone https://github.com/HKUDS/nanobot.git nanobot
  bash scripts/create_env.sh

EOF
  exit 1
fi

if [ ! -d "${VENV_DIR}" ]; then
  "${PYTHON_BIN}" -m venv "${VENV_DIR}"
fi

"${VENV_DIR}/bin/python" -m pip install \
  --index-url "${PIP_INDEX_URL}" \
  -e '.[dev]' \
  -e ./nanobot

echo "Environment ready: ${VENV_DIR}"
echo "Activate with: source .venv/bin/activate"
