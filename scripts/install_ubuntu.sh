#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
VENV_DIR="${PROJECT_DIR}/.venv"
DESKTOP_DIR="${HOME}/.local/share/applications"
SYSTEMD_DIR="${HOME}/.config/systemd/user"

echo "==> Installing VideoPlayTool Linux in: ${PROJECT_DIR}"

# 1. Create Python virtual environment
if [[ ! -d "${VENV_DIR}" ]]; then
  echo "==> Creating Python 3 virtual environment (.venv)..."
  python3 -m venv "${VENV_DIR}"
fi

echo "==> Installing Python dependencies..."
"${VENV_DIR}/bin/pip" install --upgrade pip >/dev/null
"${VENV_DIR}/bin/pip" install -r "${PROJECT_DIR}/requirements.txt"

# 2. Check FFmpeg availability
if command -v ffmpeg >/dev/null 2>&1; then
  echo "==> System FFmpeg detected: $(command -v ffmpeg)"
else
  echo "==> System FFmpeg not found on PATH; bundled imageio-ffmpeg inside .venv will be used automatically."
  echo "    (Optional) For best performance & hardware decoding, run: sudo apt install ffmpeg"
fi

# 3. Make scripts executable
chmod +x "${PROJECT_DIR}/scripts/run.sh" "${PROJECT_DIR}/scripts/install_ubuntu.sh"

# 4. Register Ubuntu / Pop!_OS .desktop launcher + VideoPlayTool:// URI handler
mkdir -p "${DESKTOP_DIR}"
DESKTOP_FILE="${DESKTOP_DIR}/videoplaytool-linux.desktop"
cat > "${DESKTOP_FILE}" <<EOF
[Desktop Entry]
Name=VideoPlayTool Linux
Comment=Open-source Linux camera VMS & VideoPlayTool bridge for Xiongmai/JFTech DVRs
Exec=${PROJECT_DIR}/scripts/run.sh %u
Icon=camera-video
Terminal=false
Type=Application
Categories=AudioVideo;Video;Network;
MimeType=x-scheme-handler/videoplaytool;
StartupNotify=true
EOF

if command -v xdg-mime >/dev/null 2>&1; then
  xdg-mime default videoplaytool-linux.desktop x-scheme-handler/videoplaytool || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "${DESKTOP_DIR}" || true
fi

# 5. Generate optional systemd user service (not auto-enabled unless user chooses)
mkdir -p "${SYSTEMD_DIR}"
SERVICE_FILE="${SYSTEMD_DIR}/videoplaytool-linux.service"
cat > "${SERVICE_FILE}" <<EOF
[Unit]
Description=VideoPlayTool Linux Backend & /Cmd-WebLocalCtrl Bridge
After=network-online.target

[Service]
Type=simple
WorkingDirectory=${PROJECT_DIR}
ExecStart=${VENV_DIR}/bin/python -m backend.main
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF

echo ""
echo "==> Installation complete!"
echo "    Start manually:         ${PROJECT_DIR}/scripts/run.sh"
echo "    Web UI URL:             http://127.0.0.1:8090"
echo "    Bridge URL:             http://127.0.0.1:54455/Cmd-WebLocalCtrl"
echo "    URI scheme registered:  VideoPlayTool://"
echo "    Optional background daemon:"
echo "      systemctl --user daemon-reload && systemctl --user enable --now videoplaytool-linux"
