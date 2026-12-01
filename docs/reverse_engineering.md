# Reverse Engineering Report: `VideoPlayToolSetup.exe`

## 1. Executive Summary

`VideoPlayToolSetup.exe` (47,126,299 bytes, PE32 NSIS-3 Unicode self-extracting installer) packages **Xiongmai / JFTech `VideoPlayTool` v4.0.9.1** (build date `2026-09-15`) along with **Web UI v5.1.3.8** (`Web/WebVersion.txt`).

Its purpose on Windows is to replace legacy ActiveX / NPAPI browser plugins for Xiongmai/XMeye DVRs, NVRs, and IP cameras by running a local HTTP + WebSocket daemon (`VideoPlayTool.exe`) that spawns native Qt5 + FFmpeg + `XNetSDK.dll` worker processes (`VideoPlugin_x64.exe`) rendering video overlays onto browser windows.

Because all camera communication uses the open-documented **Xiongmai DVRIP / Sofia TCP protocol (port 34567)** + **UDP discovery (port 34569)** and all local browser control uses plain **HTTP JSON + WebSockets**, the entire system can be replaced natively on **Ubuntu / Pop!_OS** without Wine or closed-source Windows DLLs.

---

## 2. Extracted Binary & Asset Inventory

| Path in Installer | Architecture / Type | Role |
|---|---|---|
| `Bin/VideoPlayTool.exe` | PE64 (x86-64, Qt5 + Winsock) | Local HTTP/WebSocket daemon & process manager. PDB path: `D:\Workshop\BrowserPlugin\bin\VideoPlayTool.pdb` |
| `Bin/VideoPlugin_x64.exe` | PE64 (x86-64, Qt5 Widgets) | Per-session worker: DVRIP/SDK client, H.264/H.265 decoder, floating Qt5 `PlayWidget` / `CRealPlayWidget` |
| `Bin/XNetSDK.dll` | PE64 (9.6 MB compressed) | Xiongmai XNetSDK (TCP 34567 DVRIP, Cloud/NAT, device config, streams) |
| `Bin/NetSdk.dll` | PE64 | Xiongmai legacy `H264_DVR_*` SDK wrapper |
| `Bin/H264Play.dll` & `StreamReader.dll` | PE64 | Proprietary frame wrapper demuxer (`0x00 0x00 0x01 0xFC/FD/FA`) + decoder bridge |
| `Bin/avcodec.dll`, `avformat.dll`, `avfilter.dll`, `avutil.dll`, `swscale.dll`, `swresample.dll` | PE64 | Standard FFmpeg libraries (LGPLv3) |
| `Bin/Browse.exe` | PE64 | Auxiliary Windows file/folder dialog helper |
| `Bin/CStreamDetectionTool.exe` | PE64 | Stream health tester using `NetSDK.dll` + `avcodec.dll` (reads `Bin/OprEn.ini`, default port `34567`) |
| `Bin/VideoPlayToolVersion.ini` | INI | Version metadata (`version=4.0.9.1`, `PrintLogEn=1`, `PreviewNum=8`) |
| `Web/html/*`, `Web/plugin/*`, `Web/lg/*.xml` | HTML / JS / CSS / XML | Complete unminified camera web UI (`live`, `playback`, `config`, `alarm`, `login`) + 30 language packs (`English.xml`, `Brazilian.xml`, etc.) |

---

## 3. Reverse-Engineered Local Control Protocol (`VideoPlayTool.exe`)

### 3.1 Port Binding (Disassembly Verified)

From disassembly of `VideoPlayTool.exe` at virtual address `0x140068c10` (`Bind Port:%1 nRet = %2` XREF at `0x140068cd0`):

```asm
140068c10: movl  $0xd4b7, 0x34(%rsp)   ; start_port = 54455
...
140068c1e: inc   %eax                  ; port++
140068c24: cmpl  $0xd4c1, 0x34(%rsp)   ; end_port   = 54465
140068c2c: jg    0x140068f31
```

- **Local HTTP Control Port**: Scans **`127.0.0.1:54455`** through **`54465`** (default **`54455`**; overrideable via `ClientCfg.ini` -> `[Port] HttpPort=...`, loaded at `0x1400794b8`).
- **Custom URI Scheme**: `VideoPlayTool://1` (called by `Web/plugin/class.js:1072` to wake up the local daemon from a browser).
- **HTTP Endpoint**: `POST http://127.0.0.1:54455/Cmd-WebLocalCtrl` (`Content-Type: application/json`).

### 3.2 `/Cmd-WebLocalCtrl` Requests & Responses

| `MainType` | `SubType` | Purpose | Response JSON |
|---:|---:|---|---|
| `1` | `0` | Plugin version & capability handshake | `{"MainRsp":1,"SubRsp":0,"Version":"V5.1.3.8","WebStyle":"...","ExeVersion":"4.0.9.1","AutoPreviewNum":8,"Ret":100}` |
| `33` | `0` | Initialize logging & WebStyle check | `{"MainRsp":33,"SubRsp":0,"PrintLogEn":1,"Ret":100}` |
| `99` | `0` | Request WebSocket port for `/VideoPlay` session | `{"MainRsp":99,"SubRsp":0,"port":54455,"Ret":100}` |

### 3.3 `/VideoPlay` WebSocket Protocol (`Web/plugin/class.js` & `VideoPlugin_x64.exe`)

After `MainType: 99`, the browser opens `ws://127.0.0.1:<port>/VideoPlay` and exchanges JSON commands routed to `CPluginManage::onMainMsg*` handlers:

| `MainType` | Handler / Domain | Key `SubType` Operations |
|---:|---|---|
| `2` | Page switch | Switch active view (`live`, `playback`, `config`) |
| `3` | Split layout | Window grid split count (`1`, `4`, `9`, `16`) |
| `4` | Live Preview (`onMainMsgPreview`) | `0`=Start RealPlay, `1`=Stop, `2`=Snapshot, `3`=Color, `5`=Fullscreen, `6/7`=Record, `8/9`=Audio, `10`=StopAll, `12/13`=DigitalZoom, `17/18`=AspectRatio |
| `5` | Playback | `33`=Calendar, `34`=SearchFiles, `35`=PlayByTime, `36`=PlayMode, `39`=PlayByName, `40`=PlaybackCtrl (Pause/Resume/Seek/Speed), `41..46`=Download/Stop |
| `6` | Local Play / Talk | `0`=Start, `1..4`=Controls |
| `8` | Login (`onMainMsgLogin`) | Connect to camera IP/Port/User/Pass |
| `9` | Logout (`onMainMsgLogout`) | Disconnect active device session |
| `11` | Select Window | Set active video tile index |
| `12` | Show/Hide/Move Plugin | Overlay geometry (`Left`, `Top`, `Width`, `Height`) — replaced natively by HTML5 DOM `<video>`/`<canvas>` on Linux |
| `16` | Talk / Audio (`onMainMsgTalk`) | `0`=Start Talk, `1/2/3`=Stop/Control |
| `18` | Client Config (`onMainMsgClientConfig`) | `48/49`=Browse paths, `50`=Save `RecPath`/`CapPath`/`DownPath`, `51/52`=Load config |
| `20` | Alarm (`onMainMsgAlarmType`) | Subscribe / unsubscribe alarm notifications |
| `24` | PTZ Control | Directional pan/tilt, zoom, focus, iris, presets (`Channel`, `Preset`, `Step`) |
| `28`/`29` | Voice Custom / Speed | Custom audio alerts & speed control |
| `36`/`37`/`38` | Detection / Version / AES | Motion/AI zone config, version check, optional AES key negotiation |

### 3.4 `WSMsgID` Device Configuration IDs (`Web/plugin/common.js`)

The Web UI maps 42 config/management IDs (`WsMsgID_ABILITY_GET = 0`, `WsMsgID_SYSINFO_REQ = 1`, `WsMsgID_CONFIG_GET = 3`, `WsMsgID_CONFIG_SET = 5`, `WSMsgID_LOGSEARCH_REQ = 10`, `WSMsgID_SYSMANAGER_REQ = 11`, `WSMsgID_DSIKMANAGER_REQ = 12`, `WSMsgID_USERS_GET = 15`, `WSMsgID_GROUPS_GET = 16`, etc.) directly onto Xiongmai DVRIP JSON commands.

---

## 4. Xiongmai / JFTech DVRIP (Sofia) Protocol Specification

`XNetSDK.dll` and `NetSdk.dll` talk directly to cameras/DVRs over **TCP port `34567`** using a 20-byte binary header followed by a UTF-8 JSON payload (or raw media bytes on media claim sockets):

```text
Offset  Size  Type     Field
------  ----  -------  -----------------------------------------
0       1     uint8    head (0xFF)
1       1     uint8    version (0x00 or 0x01)
2       2     uint16   reserved (0x0000)
4       4     uint32   session_id (little-endian, 0 before login)
8       4     uint32   sequence_number (little-endian)
12      1     uint8    total_packets (0 or 1 for single packet)
13      1     uint8    current_packet (0-based index)
14      2     uint16   msg_id (little-endian command code)
16      4     uint32   data_len (little-endian payload length)
20      N     bytes    JSON payload (null/newline terminated) or raw media
```

### Key DVRIP Message IDs

| Message ID | Name | Purpose |
|---:|---|---|
| `1000` / `1001` | `LOGIN_REQ` / `RSP` | Authenticate using Sofia 8-char MD5 password hash; returns `SessionID`, `ChannelNum` |
| `1002` / `1003` | `LOGOUT_REQ` / `RSP` | Close session |
| `1006` / `1007` | `KEEPALIVE_REQ` / `RSP` | Periodic session heartbeat (every 20s) |
| `1020` / `1021` | `SYSINFO_REQ` / `RSP` | `SystemInfo`, `StorageInfo`, `WorkState` |
| `1040` / `1041` | `CONFIG_SET` / `RSP` | Write device JSON config (`General.General`, `NetWork.NetCommon`, `Simplify.Encode`, `Detect.*`, etc.) |
| `1042` / `1043` | `CONFIG_GET` / `RSP` | Read device JSON config |
| `1360` / `1361` | `ABILITY_GET` / `RSP` | Query device capabilities (`SystemFunction`, `EncodeCapability`) |
| `1400` / `1401` | `PTZ_REQ` / `RSP` | `OPPTZControl` (Direction, Zoom, Focus, Iris, Presets) |
| `1410` / `1413` | `MONITOR_REQ` / `CLAIM` | Live video stream (`OPMonitor`: Main/Extra stream over secondary TCP socket) |
| `1420` / `1424` | `PLAY_REQ` / `CLAIM` | Recorded video playback & download (`OPPlayBack`) |
| `1430` / `1432` / `1434` | `TALK_REQ` / `DATA` / `CLAIM` | Two-way audio (`OPTalk`, G.711A 8 kHz) |
| `1440` / `1441` | `FILESEARCH_REQ` / `RSP` | Recording search (`OPFileQuery` & calendar queries) |
| `1450` / `1451` | `SYSMANAGER_REQ` / `RSP` | `OPMachine` (Reboot / Shutdown) |
| `1472` / `1474` | `USERS_GET` / `GROUPS_GET` | Account and role management |
| `1500` / `1504` | `GUARD_REQ` / `ALARM_REQ` | Real-time alarm push (`MotionDetect`, `HumanDetect`, `VideoLoss`, etc.) |
| `1530` / `1531` | `IPSEARCH_REQ` / `RSP` | UDP port `34569` broadcast LAN device discovery |

### Sofia Password Hash Algorithm

Xiongmai devices authenticate with `EncryptType: "MD5"` using a custom 8-character compression of the 16-byte MD5 digest:
- For each pair of bytes `(digest[2*i], digest[2*i+1])` (`i = 0..7`):
  - `n = (digest[2*i] + digest[2*i+1]) % 62`
  - Map `0..9` -> `'0'..'9'`, `10..35` -> `'A'..'Z'`, `36..61` -> `'a'..'z'`.

### Proprietary Media Packet Headers (`H264Play.dll` Equivalent)

Live and playback media sockets send DVRIP packets (`msg_id = 1412` / `1422`) whose payloads contain Xiongmai's proprietary frame wrapper headers:
- `0x00 0x00 0x01 0xFC`: Video I-Frame (16-byte header: 4B magic + 1B codec/fps + 1B width/8 + 1B height/8 + 1B fps + 4B timestamp + 4B payload_len)
- `0x00 0x00 0x01 0xFD`: Video P-Frame (8-byte header: 4B magic + 4B payload_len)
- `0x00 0x00 0x01 0xFE`: JPEG / Snapshot frame (8-byte header)
- `0x00 0x00 0x01 0xFA`: Audio frame — G.711A (8-byte header: 4B magic + 2B type/rate + 2B payload_len)
- `0x00 0x00 0x01 0xF9`: Auxiliary / metadata frame (8-byte header)

Stripping these headers yields standard Annex-B **H.264 / H.265** video streams and raw **G.711A** audio streams directly consumable by FFmpeg on Linux.
