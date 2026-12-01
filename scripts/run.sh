#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
VENV_PY="${PROJECT_DIR}/.venv/bin/python"
URL="http://127.0.0.1:8090"
URI_ARG="${1:-}"

if [[ ! -x "${VENV_PY}" ]]; then
  echo "Virtual environment not found. Running scripts/install_ubuntu.sh first..."
  bash "${PROJECT_DIR}/scripts/install_ubuntu.sh"
fi

# Check if already running on port 8090
if curl -sf "${URL}/api/health" >/dev/null 2>&1; then
  echo "[VideoPlayTool Linux] Server already running at ${URL}"
  if command -v xdg-open >/dev/null 2>&1 && [[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]]; then
    xdg-open "${URL}" >/dev/null 2>&1 &
  fi
  exit 0
fi

# If invoked via VideoPlayTool:// URI handler from a browser, daemonize & open UI
if [[ "${URI_ARG}" == videoplaytool://* || "${URI_ARG}" == VideoPlayTool://* ]]; then
  LOG_FILE="${HOME}/.config/videoplaytool-linux/server.log"
  mkdir -p "$(dirname "${LOG_FILE}")"
  nohup "${VENV_PY}" -m backend.main --config "${PROJECT_DIR}/config/settings.ini" >"${LOG_FILE}" 2>&1 &
  for _ in $(seq 1 30); do
    if curl -sf "${URL}/api/health" >/dev/null 2>&1; then
      break
    fi
    sleep 0.2
  done
  if command -v xdg-open >/dev/null 2>&1 && [[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]]; then
    xdg-open "${URL}" >/dev/null 2>&1 &
  fi
  exit 0
fi

# Foreground interactive mode
cd "${PROJECT_DIR}"
if command -v xdg-open >/dev/null 2>&1 && [[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]]; then
  (
    for _ in $(seq 1 30); do
      if curl -sf "${URL}/api/health" >/dev/null 2>&1; then
        xdg-open "${URL}" >/dev/null 2>&1 || true
        break
      fi
      sleep 0.25
    done
  ) &
fi

exec "${VENV_PY}" -m backend.main --config "${PROJECT_DIR}/config/settings.ini" "$@"
