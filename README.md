# VideoPlayTool Linux — Open-Source Camera VMS & Bridge

An open-source, fully customizable **Ubuntu / Pop!_OS** native replacement for the Windows installer `VideoPlayToolSetup.exe` (**Xiongmai / JFTech `VideoPlayTool` v4.0.9.1** + **Web UI v5.1.3.8**).

No Wine and no closed-source Windows `.exe` or `.dll` binaries are required. Every component—the **Xiongmai DVRIP / Sofia protocol client**, **FFmpeg live/playback media pipeline**, **`/Cmd-WebLocalCtrl` browser compatibility bridge**, and **zero-build HTML5/JS web interface**—is open, modular, and easy to modify.

> For the complete binary analysis, disassembly findings (`127.0.0.1:54455..54465`), `MainType`/`SubType` tables, and DVRIP wire-format spec, see [`docs/reverse_engineering.md`](docs/reverse_engineering.md).

---

## Architecture

```mermaid
flowchart LR
    Browser["Linux Browser (Chrome / Firefox)"] -->|"HTTP + WebSocket + MSE fMP4 / MJPEG"| App["FastAPI Dashboard (:8090)"]
    CamWeb["Camera Built-in Web UI / VideoPlayTool://"] -->|"POST /Cmd-WebLocalCtrl & WS /VideoPlay"| Bridge["Drop-in Bridge (:54455)"]
    App --> Engine["Pure-Python Async DVRIP Client"]
    Bridge --> Engine
    Engine -->|"TCP 34567 (Control, Live, Playback, PTZ, Talk, Alarms)"| Cam["Xiongmai / XMeye / JFTech Cameras & DVRs"]
    Engine -->|"UDP 34569 (LAN Auto-Discovery)"| Cam
    Engine --> Media["FFmpeg Pipeline (fMP4 MSE, MJPEG, MP4 Record, JPEG Snap, G.711A Audio)"]
```

---

## Key Features

- **Zero-Binary Pure-Python DVRIP Engine (`backend/dvrip/`)**:
  - Connects directly over **TCP port `34567`** using Xiongmai's 20-byte binary framing and Sofia 8-char MD5 authentication.
  - **UDP port `34569` LAN Auto-Discovery** finds compatible IP cameras and DVRs automatically.
  - Built-in proprietary media demuxer (`0x00 0x00 0x01 0xFC/FD/FE/FA/F9`) replaces `H264Play.dll` and `StreamReader.dll`.
- **Multi-Camera Live View**:
  - Sequential tile placement (`Tile #1 → #2 → #3 → #4...`) with automatic grid expansion (`1×1 → 2×2 → 3×3 → 4×4`) and stream preservation when switching grid layouts.
  - **Play All** opens all online/saved cameras across the grid automatically.
  - Supports **H.264** and **H.265/HEVC** (including 6 MP cameras, automatically transcoded to browser-compatible H.264 Baseline 4.1 for **MSE fMP4**) plus **MJPEG** fallback.
  - **JPEG Snapshots** (`~/Pictures/VideoPlayTool`), **Local `.mp4` Recording** (`~/Videos/VideoPlayTool`), **Digital Zoom**, and **Fullscreen**.
- **PTZ & Two-Way Audio**:
  - Click-to-nudge and press-and-hold PTZ directional pad, Zoom, Focus, Speed slider, and Presets (`Set` / `Go`).
  - **Invert L/R** (enabled by default for consumer Xiongmai IPCs) and **Invert U/D** (for ceiling-mounted cameras), persisted in `localStorage`.
  - **🔊 Listen (Camera Audio)**: Real-time 8 kHz G.711A → Web Audio playback from the camera microphone.
  - **🎤 Two-Way Talk (`OPTalk`)**: Captures your Linux/PipeWire microphone, downsamples cleanly to 8 kHz mono G.711A, and transmits to the camera speaker.
- **Playback**:
  - Select any camera and date to search DVR/SD card recordings.
  - Interactive **24-hour color-coded timeline** (green = Normal, red = Motion/Alarm), Pause/Resume/Stop controls, and one-click **`.mp4` clip download**.
- **Edit Camera Settings (Visual + Raw JSON)**:
  - **Edit** saved camera profiles (Name, IP, TCP/HTTP ports, Username, Password) directly from the sidebar.
  - Visual configuration forms for **Image & Orientation** (`Camera.Param`: Flip, Mirror, BLC, Anti-Flicker, Day/Night, Exposure), **Video & Audio Encoding** (`Simplify.Encode`: H.264/H.265, Resolution, FPS, Bitrate, Audio), **Motion Detection** (`Detect.MotionDetect`), and **General Settings** (`General.General`).
  - **Open Raw JSON Editor** to inspect or write any Xiongmai JSON configuration section, plus System/Storage/Users overview and Remote Reboot.
- **Alarms, Debug Inspector & Drop-In Browser Bridge**:
  - Real-time alarm push feed (`GUARD_REQ` / `ALARM_REQ`) and live DVRIP + `/Cmd-WebLocalCtrl` traffic monitor.
  - Compatible `POST http://127.0.0.1:54455/Cmd-WebLocalCtrl` & `ws://127.0.0.1:54455/VideoPlay` bridge plus Ubuntu/Pop!_OS **`VideoPlayTool://`** desktop URI scheme registration.
  - Bilingual UI (**English** & **Português BR**).

---

## Project Structure

```text
sistemas_cameras/
├── VideoPlayToolSetup.exe          # Original Windows installer (kept untouched)
├── extracted/                      # Extracted reference archive (gitignored)
├── docs/
│   └── reverse_engineering.md      # Complete binary & protocol RE documentation
├── config/
│   └── settings.ini                # Open configuration file (ports, paths, FFmpeg, debug)
├── backend/
│   ├── main.py                     # FastAPI entry point (Dashboard :8090 + Bridge :54455)
│   ├── config_store.py             # INI settings & persistent device profile store
│   ├── state.py                    # Shared runtime state, frame/audio buses, debug ring buffer
│   ├── dvrip/
│   │   ├── constants.py            # DVRIP MsgIDs, PTZ commands, RET_CODES, frame magics
│   │   ├── protocol.py             # 20-byte framing, Sofia MD5 hash, MediaDemuxer
│   │   ├── client.py               # Async TCP 34567 client (live, playback, PTZ, talk, cfg, alarms)
│   │   ├── discovery.py            # UDP 34569 LAN scanner
│   │   └── mock_server.py          # Built-in MockDVRIPServer for offline automated tests
│   ├── media/
│   │   ├── ffmpeg_utils.py         # Auto-detects /usr/bin/ffmpeg or imageio-ffmpeg fallback
│   │   ├── streamer.py             # Async FFmpeg fMP4 (MSE) & MJPEG streamer
│   │   ├── recorder.py             # JPEG snapshots & local MP4 recording / remuxing
│   │   └── audio.py                # Pure-Python ITU-T G.711 A-law codec (Python 3.12+)
│   ├── bridge/
│   │   └── local_ctrl.py           # Drop-in /Cmd-WebLocalCtrl & /VideoPlay WebSocket bridge
│   └── api/
│       ├── devices.py              # Device CRUD, connect/disconnect, UDP discovery
│       ├── live.py                 # Live video WS, live audio WS, snapshots, MP4 recording
│       ├── playback.py             # Recording search, playback WS, MP4 clip download
│       ├── ptz_audio.py            # PTZ control & two-way talk WS
│       ├── config.py               # System overview, users, section GET/PUT, reboot
│       └── alarms.py               # Live alarm WS & protocol debug stream
├── frontend/
│   ├── index.html                  # Zero-build single-page VMS dashboard
│   ├── css/style.css               # Editable dark-mode stylesheet
│   └── js/                         # Modular ES6 frontend (app, api, player, live, playback, config, alarms)
├── scripts/
│   ├── install_ubuntu.sh           # Venv setup, deps, .desktop launcher & VideoPlayTool:// URI handler
│   └── run.sh                      # Single-command launcher (opens browser automatically)
├── tests/                          # Pytest unit & integration test suite
├── pytest.ini
├── requirements.txt
└── README.md
```

---

## Linux Requirements & Installation (Ubuntu / Pop!_OS)

### System Requirements
- **Operating System**: Ubuntu 22.04 / 24.04 LTS, Pop!_OS 22.04 / 24.04 LTS, or compatible Debian-based Linux (`x86_64` or `arm64`).
- **Python**: Python `3.10+` with `venv` and `pip` (tested on Python `3.12.3`).
- **System Packages (`apt`)**:
  - **Required**: `python3`, `python3-venv`, `python3-pip`, `curl`, `xdg-utils`, `desktop-file-utils`
  - **Recommended**: `ffmpeg` *(optional — if not installed on `PATH`, the app automatically uses the bundled `imageio-ffmpeg` binary inside `.venv` with zero `sudo` required)*
  - **Optional (only if re-extracting `VideoPlayToolSetup.exe`)**: `p7zip-full`
- **Browser**: Any modern Linux browser with MediaSource Extensions (MSE) and Web Audio API (Chrome, Chromium, Brave, or Firefox).
- **Audio (Two-Way Talk & Listen)**: Working PipeWire or PulseAudio session; open the UI at `http://127.0.0.1:8090` (or `localhost:8090`) so the browser allows microphone access.
- **Network / Firewall Ports**:
  - **Localhost only**: TCP `8090` (Web Dashboard) and TCP `54455`–`54465` (Drop-in `/Cmd-WebLocalCtrl` Bridge).
  - **LAN to Cameras**: Outbound TCP `34567` (DVRIP control, live video, playback, PTZ, audio) and UDP `34569` (LAN broadcast auto-discovery on the same subnet). If you use `ufw` and LAN Scan finds no cameras, allow UDP `34569` on your LAN interface (`sudo ufw allow in proto udp to any port 34569`).

### Install System Packages (Fresh Ubuntu / Pop!_OS)
```bash
sudo apt update && sudo apt install -y \
  python3 python3-venv python3-pip curl xdg-utils desktop-file-utils ffmpeg
```

*(If you also want to extract `VideoPlayToolSetup.exe` yourself, add `p7zip-full`.)*

### Python Dependencies (`requirements.txt`)
Installed automatically into `.venv/` by `./scripts/install_ubuntu.sh`:
- `fastapi`, `uvicorn[standard]`, `websockets`, `pydantic` — Async HTTP/WebSocket backend & bridge
- `imageio-ffmpeg` — Self-contained FFmpeg fallback binary
- `pymysql`, `cryptography` — MySQL 8.0 persistence, Fernet credential encryption, PBKDF2 & HMAC tokens
- `httpx`, `pytest`, `pytest-asyncio` — Automated unit & integration testing

### One-Command App Setup
```bash
./scripts/install_ubuntu.sh
```
*(If you moved or renamed the project folder and `.venv/bin/pip` reports `bad interpreter`, recreate `.venv` with `rm -rf .venv && ./scripts/install_ubuntu.sh`.)*
This script:
1. Creates `.venv` and installs all dependencies from [`requirements.txt`](requirements.txt).
2. Installs `~/.local/share/applications/videoplaytool-linux.desktop` and registers the **`VideoPlayTool://`** URI handler via `xdg-mime`.
3. Generates an optional user systemd service at `~/.config/systemd/user/videoplaytool-linux.service`.

Verify the URI handler registration:
```bash
xdg-mime query default x-scheme-handler/videoplaytool
# Expected output: videoplaytool-linux.desktop
```

---

## Running the Application

### Foreground Launch (Recommended)
```bash
./scripts/run.sh
```
- **Web Dashboard**: `http://127.0.0.1:8090`
- **Drop-In Bridge**: `http://127.0.0.1:54455/Cmd-WebLocalCtrl`

### Optional Background Service (Auto-Start on Login)
```bash
systemctl --user daemon-reload
systemctl --user enable --now videoplaytool-linux
systemctl --user status videoplaytool-linux
```

### CLI Options
```bash
.venv/bin/python -m backend.main --help
# --config PATH   Custom settings.ini path
# --host HOST     Override dashboard bind host (default: 127.0.0.1)
# --port PORT     Override dashboard bind port (default: 8090)
# --no-bridge     Disable the secondary 54455 bridge listener
```

---

## Docker + Protection Layer (Optional MySQL)

Run VideoPlayTool Linux in Docker with `network_mode: host` so the containerized app accesses the main machine's LAN directly for UDP `34569` camera discovery and TCP `34567` video streams.

### Option A: Default Standalone Docker (Local JSON Storage, No MySQL)
```bash
# 1. Configure secrets
cp .env.example .env
# Edit .env (set VPT_AUTH_SECRET, VPT_ADMIN_PASSWORD, etc.)

# 2. Build and start VideoPlayTool Linux
docker compose up -d --build

# 3. View logs / verify health
docker compose ps
docker compose logs -f videoplaytool
curl http://127.0.0.1:8090/api/health
```

### Option B: Optional MySQL 8.0 Stack (`docker-compose-mysql.yml`)
Uses `mysql:8.0` bound to `127.0.0.1:3307` (avoiding host `3306` conflicts) with Fernet-encrypted camera credentials, automatic SQL migrations, and idempotent seeders:
```bash
cp .env.example .env
docker compose -f docker-compose-mysql.yml up -d --build
# docker compose -f docker-compose-mysql.yml down   # stop stack
```

#### Migrations & Seeders CLI
Migrations (`backend/migrations/versions/*.sql`) and seeders (`backend/seeders/`) run automatically on startup, or can be invoked manually:
```bash
# Inside Docker (uses the container's global python — no .venv inside /app):
docker exec -it videoplaytool-app python -m backend.migrations --status
docker exec -it videoplaytool-app python -m backend.migrations
docker exec -it videoplaytool-app python -m backend.seeders
docker exec -it videoplaytool-app python -m backend.seeders --with-viewer

# Directly on the Ubuntu / Pop!_OS host (requires .venv):
.venv/bin/python -m backend.migrations --status
.venv/bin/python -m backend.migrations
.venv/bin/python -m backend.seeders
.venv/bin/python -m backend.seeders --with-viewer
```

### What the Protection Layer Includes
- **Encrypted Camera Credentials in MySQL (`backend/db.py`, `backend/crypto.py`)**: Camera passwords are encrypted at rest using **Fernet (AES-128-CBC + HMAC-SHA256)** before being stored in MySQL (`devices.password_enc`), and dashboard user passwords are hashed with **PBKDF2-HMAC-SHA256** (`200,000` iterations).
- **Middleware Control (`backend/middleware/protection.py`)**:
  - **Authentication & RBAC**: Protects `/api/*` and `/ws/*` with signed HMAC-SHA256 session tokens (`Authorization: Bearer`, cookie `vpt_token`, or `?token=` for WebSockets). Supports `admin` (full control) and `viewer` (read-only live/playback) roles.
  - **Sliding-Window Rate Limiting**: Throttles API requests (`VPT_RATE_LIMIT_PER_MIN`) and brute-force login attempts (`VPT_LOGIN_RATE_LIMIT_PER_MIN`), returning `429 Too Many Requests`.
  - **IP / CIDR Allowlist**: Optional `VPT_ALLOWED_IPS` restriction (e.g., `127.0.0.1,192.168.1.0/24`).
  - **Security Headers & Audit Log**: Adds `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Cache-Control: no-store`, and logs mutating requests and auth failures to MySQL `audit_logs` (`GET /api/auth/audit`).

---

## Usage Guide

1. **Discover or Add Cameras**:
   - Click **Scan LAN** in the sidebar to broadcast on UDP `34569` and auto-import Xiongmai/XMeye cameras on your network, or click **+ Add** to enter IP, port (`34567`), username, and password manually.
   - Click **Edit** on any camera card to update its name, IP, port, username, or password (leave password blank to keep the existing saved password).
2. **Watch Multiple Cameras (Live View)**:
   - Click **Connect** (or **▶ Open Live**) on each camera — cameras automatically fill `Tile #1 → #2 → #3 → #4...` and expand the grid (`1×1 → 2×2 → 3×3 → 4×4`) without stopping active streams.
   - Or click **Play All** to open all online/saved cameras across the grid at once.
   - Switch between **Main (HD)** / **Sub (SD)** and **MSE fMP4** / **MJPEG** in the top bar.
   - Click any tile to target it for **Snapshot**, **Start Record**, **Digital Zoom**, **PTZ**, and **Audio**.
3. **PTZ & Audio**:
   - Click arrows for a quick nudge or press-and-hold for continuous movement.
   - Use **Invert L/R** (on by default for consumer Xiongmai IPCs) and **Invert U/D** (for ceiling-mounted cameras) if movement directions are reversed.
   - Click **🔊 Listen (Camera Audio)** to hear live audio from the selected tile, and **🎤 Start Two-Way Talk** to speak to the camera speaker.
4. **Playback**:
   - Open the **Playback** tab, choose a **Camera** and **Date**, and click **Search Recordings**.
   - Click any segment in the list or on the 24-hour color-coded timeline to play, or click **⬇ Download MP4** to export a standard `.mp4` clip.
5. **Edit Camera Settings (`Configuration` Tab)**:
   - Click **⚙** on any camera card (or choose a camera in the **Configuration** toolbar) to load its live settings.
   - Edit **Image & Orientation**, **Video & Audio Encoding**, **Motion Detection**, or **General Settings**, then click **Save** (per card) or **💾 Save All Settings**.
   - Use the **Open JSON Configuration Inspector / Editor** at the bottom to read/write any arbitrary Xiongmai JSON section.

---

## Configuration & Storage Paths

Edit [`config/settings.ini`](config/settings.ini) and restart the server to customize defaults:

| Setting | Default | Description |
|---|---|---|
| `[server] host / port` | `127.0.0.1:8090` | Standalone web dashboard bind address |
| `[server] bridge_port` | `54455` | Drop-in `VideoPlayTool.exe` bridge port (scans `54455..54465`) |
| `[media] ffmpeg_path` | *(auto)* | Custom FFmpeg path (blank = `/usr/bin/ffmpeg` then `imageio-ffmpeg`) |
| `[media] default_stream_mode` | `fmp4` | `fmp4` (MSE) or `mjpeg` |
| `[media] transcode_hevc_to_h264` | `true` | Auto-transcode H.265/HEVC to H.264 Baseline 4.1 for browsers |
| `[paths] recordings_dir` | `~/Videos/VideoPlayTool` | Saved `.mp4` live recordings & downloaded clips |
| `[paths] snapshots_dir` | `~/Pictures/VideoPlayTool` | Saved `.jpg` snapshots |
| `[paths] config_dir` | `~/.config/videoplaytool-linux` | Saved camera profiles (`devices.json`) |

---

## API & Bridge Reference

### Standalone REST & WebSocket Endpoints (`:8090`)

| Method / Proto | Endpoint | Description |
|---|---|---|
| `GET` | `/api/health` | Server health, resolved FFmpeg path, active bridge port |
| `GET/POST` | `/api/devices` | List or add saved camera/DVR profiles |
| `PUT/DELETE` | `/api/devices/{id}` | Edit or remove a camera profile |
| `POST` | `/api/devices/{id}/connect` | Connect & authenticate via DVRIP TCP `34567` |
| `POST` | `/api/devices/discover` | Broadcast UDP `34569` LAN camera discovery |
| `WS` | `/ws/live/{id}/{ch}?stream=Main&mode=fmp4` | Live video stream (`fmp4` or `mjpeg`) |
| `WS` | `/ws/audio/{id}/{ch}` | Live camera audio (decoded 8 kHz Int16 PCM) |
| `POST` | `/api/live/{id}/{ch}/snapshot` | Capture JPEG snapshot |
| `POST` | `/api/live/{id}/{ch}/record/{start\|stop}` | Start/stop local `.mp4` recording |
| `GET` | `/api/playback/{id}/files` | Search recordings by `start_time` / `end_time` |
| `WS` | `/ws/playback/{id}` | Stream recorded playback with Pause/Continue control |
| `POST` | `/api/playback/{id}/download` | Download & remux recorded clip to `.mp4` |
| `POST` | `/api/ptz/{id}/{ch}` | Send `OPPTZControl` (`up/down/left/right/zoom/focus/preset`) |
| `WS` | `/ws/talk/{id}` | Two-way audio upload (8 kHz Int16 PCM → G.711A `OPTalk`) |
| `GET` | `/api/config/{id}/system` | Query `SystemInfo`, `StorageInfo`, Time & `SystemFunction` |
| `GET/PUT` | `/api/config/{id}/section/{name}` | Read or write any Xiongmai JSON config section |
| `POST` | `/api/config/{id}/reboot` | Reboot camera (`OPMachine`) |
| `WS` | `/ws/alarms/{id}` & `/ws/debug` | Real-time alarm push & live protocol traffic monitor |

### Drop-In `VideoPlayTool.exe` Bridge (`:54455`)

Test the compatibility bridge directly with `curl`:
```bash
# Version / capability handshake (MainType=1)
curl -X POST http://127.0.0.1:54455/Cmd-WebLocalCtrl \
  -H "Content-Type: application/json" \
  -d '{"MainType":1,"SubType":0,"WebStyle":"general"}'

# WebSocket port negotiation (MainType=99)
curl -X POST http://127.0.0.1:54455/Cmd-WebLocalCtrl \
  -H "Content-Type: application/json" \
  -d '{"MainType":99,"SubType":0}'
```

---

## Customizing & Making Changes

- **Frontend UI (`frontend/`)**: Pure HTML5, CSS3, and ES6 Modules — **no Node/Webpack build step**. Edit any file in `frontend/` and press `Ctrl+Shift+R` in your browser.
- **FFmpeg Pipeline (`backend/media/streamer.py`)**: Customize resolution scaling, bitrate, hardware acceleration (e.g., VAAPI/NVDEC on Linux), or transcoding flags in `_build_ffmpeg_cmd()`.
- **DVRIP Protocol (`backend/dvrip/`)**: Add new message IDs in `constants.py` and methods in `client.py`.
- **Bridge Behavior (`backend/bridge/local_ctrl.py`)**: Extend `MainType` / `SubType` handlers for custom OEM camera web UIs.

---

## Testing

Run the automated unit & integration test suite (uses the built-in `MockDVRIPServer` and real FFmpeg verification):
```bash
.venv/bin/pytest -v tests/
```

---

## Troubleshooting

- **`.venv/bin/pip: bad interpreter: ... no such file or directory`**:
  Python virtual environments hardcode their original directory path. If you moved or renamed the project folder, recreate `.venv`:
  ```bash
  rm -rf .venv
  ./scripts/install_ubuntu.sh
  ```
- **Login fails with `Ret=206` ("User account is locked on camera")**:
  Xiongmai V5.07+ firmware locks login after repeated failed password attempts. Power-cycle (unplug/replug) the camera or wait ~15–30 minutes for the lockout to clear, and double-check username/password case sensitivity.
- **High-resolution (4K / 6 MP) H.265 stream takes a few seconds to start**:
  Cameras with 3-second GOPs wait for the next keyframe before starting playback. Switch **Stream** to **Sub (SD)** or **Mode** to **MJPEG** for faster startup, or change the camera's encoding codec to **H.264** in **Configuration → Video & Audio Encoding** for zero-transcode MSE playback.
- **PTZ Left/Right or Up/Down is reversed**:
  Toggle **Invert L/R** or **Invert U/D** directly below the PTZ speed slider.
- **Microphone / Two-Way Talk blocked in browser**:
  Access the dashboard via `http://127.0.0.1:8090` (or `localhost:8090`), which Chrome and Firefox treat as a secure context allowing `getUserMedia()` microphone access.
- **Changes to backend Python files didn't take effect**:
  Restart `./scripts/run.sh` (`Ctrl+C` then `./scripts/run.sh`). Frontend-only edits only require a hard browser refresh (`Ctrl+Shift+R`).
