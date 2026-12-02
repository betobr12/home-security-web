/**
 * Live View controller: 1/4/9/16 grid, stream controls, snapshots, local MP4 recording, PTZ & Two-Way Talk.
 */

import { api, authWsUrl, wsOrigin } from "./api.js";
import { StreamPlayer } from "./player.js";

export class LiveController {
  constructor(app) {
    this.app = app;
    this.gridSize = 1;
    this.selectedTile = 0;
    this.tiles = []; // { el, mediaWrap, badge, player, deviceId, channel, recording }
    this.talkWs = null;
    this.talkCtx = null;
    this.talkStream = null;
    this.listenWs = null;
    this.listenCtx = null;
    this.listenNextTime = 0;
    this._ptzActiveCmd = null;
    this._ptzRepeatTimer = null;
    this._ptzStartedAt = 0;

    this.gridEl = document.getElementById("videoGrid");
    this.streamSelect = document.getElementById("liveStreamSelect");
    this.modeSelect = document.getElementById("liveModeSelect");
    this.selectedInfoEl = document.getElementById("selectedTileInfo");

    this._bindEvents();
    this.setGrid(1);
  }

  _bindEvents() {
    document.querySelectorAll(".grid-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".grid-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        this.setGrid(Number(btn.dataset.grid));
      });
    });

    document.getElementById("btnPlayAll").addEventListener("click", () => this.playAllChannels());
    document.getElementById("btnStopAll").addEventListener("click", () => this.stopAll());

    // PTZ directional / zoom / focus controls:
    // Supports both quick clicks (min 350ms pulse) and press-and-hold (repeats every 450ms)
    document.querySelectorAll(".ptz-btn").forEach((btn) => {
      const cmd = btn.dataset.ptz;
      btn.addEventListener("pointerdown", (e) => {
        e.preventDefault();
        this._startPtzHold(cmd);
      });
      const stopHandler = () => this._stopPtzHold(cmd);
      btn.addEventListener("pointerup", stopHandler);
      btn.addEventListener("pointerleave", stopHandler);
      btn.addEventListener("pointercancel", stopHandler);
    });

    document.getElementById("btnPresetGoto").addEventListener("click", () => {
      const num = Number(document.getElementById("ptzPresetNum").value || 1);
      this._sendPtz("goto_preset", false, num);
    });
    document.getElementById("btnPresetSet").addEventListener("click", () => {
      const num = Number(document.getElementById("ptzPresetNum").value || 1);
      this._sendPtz("set_preset", false, num);
    });

    document.getElementById("btnTileSnapshot").addEventListener("click", () => this.takeSnapshot());
    document.getElementById("btnTileRecord").addEventListener("click", () => this.toggleRecord());
    document.getElementById("digitalZoomSlider").addEventListener("input", (e) => {
      const tile = this.tiles[this.selectedTile];
      if (tile?.player) tile.player.setZoom(Number(e.target.value));
    });

    document.getElementById("btnListenToggle").addEventListener("click", () => this.toggleListen());
    document.getElementById("btnTalkToggle").addEventListener("click", () => this.toggleTalk());

    const invX = document.getElementById("ptzInvertX");
    const invY = document.getElementById("ptzInvertY");
    const savedX = localStorage.getItem("vpt_ptz_invert_x");
    const savedY = localStorage.getItem("vpt_ptz_invert_y");
    if (savedX !== null) invX.checked = savedX === "true";
    if (savedY !== null) invY.checked = savedY === "true";
    invX.addEventListener("change", () => localStorage.setItem("vpt_ptz_invert_x", String(invX.checked)));
    invY.addEventListener("change", () => localStorage.setItem("vpt_ptz_invert_y", String(invY.checked)));
  }

  _syncGridButtons(count) {
    document.querySelectorAll(".grid-btn").forEach((b) => {
      b.classList.toggle("active", Number(b.dataset.grid) === count);
    });
  }

  _deviceLabel(deviceId, channel) {
    const dev = this.app.devices.find((d) => d.id === deviceId);
    const name = dev ? dev.name : deviceId;
    if (dev && (dev.channels || 1) <= 1) return name;
    return `${name} • CH ${channel + 1}`;
  }

  setGrid(count, preserveStreams = true) {
    // Snapshot currently playing streams in strict sequential order before rebuilding DOM
    const saved = preserveStreams
      ? this.tiles
          .filter((t) => t.deviceId)
          .map((t) => ({ deviceId: t.deviceId, channel: t.channel, stream: t.stream, mode: t.mode }))
      : [];

    this.stopAll();
    this.gridSize = count;
    this._syncGridButtons(count);
    this.gridEl.className = `video-grid grid-${count}`;
    this.gridEl.innerHTML = "";
    this.tiles = [];

    for (let i = 0; i < count; i++) {
      const el = document.createElement("div");
      el.className = `video-tile${i === 0 ? " selected" : ""}`;
      el.innerHTML = `
        <div class="tile-media" style="width:100%;height:100%;display:flex;align-items:center;justify-content:center;min-width:0;min-height:0;">
          <div class="tile-empty">Tile #${i + 1}<br/>Click a camera on the left</div>
        </div>
        <div class="tile-overlay">
          <span class="tile-badge">Tile #${i + 1}</span>
          <div class="tile-controls">
            <button class="btn btn-sm tile-fs" title="Fullscreen">⛶</button>
            <button class="btn btn-sm tile-stop" title="Stop">✕</button>
          </div>
        </div>
      `;
      const tileObj = {
        index: i,
        el,
        mediaWrap: el.querySelector(".tile-media"),
        badge: el.querySelector(".tile-badge"),
        player: null,
        deviceId: null,
        channel: 0,
        stream: null,
        mode: null,
        recording: false,
      };
      el.addEventListener("click", () => this.selectTile(i));
      el.querySelector(".tile-stop").addEventListener("click", (e) => {
        e.stopPropagation();
        this.stopTile(i);
      });
      el.querySelector(".tile-fs").addEventListener("click", (e) => {
        e.stopPropagation();
        if (document.fullscreenElement) document.exitFullscreen();
        else el.requestFullscreen?.();
      });
      this.gridEl.appendChild(el);
      this.tiles.push(tileObj);
    }

    // Restore previously playing streams into Tiles #1, #2, #3... in order
    const restoreCount = Math.min(saved.length, count);
    for (let i = 0; i < restoreCount; i++) {
      const s = saved[i];
      this.playChannel(s.deviceId, s.channel, i, { stream: s.stream, mode: s.mode });
    }
    this.selectTile(Math.min(this.selectedTile, count - 1));
  }

  selectTile(idx) {
    this.selectedTile = Math.min(idx, this.tiles.length - 1);
    this.tiles.forEach((t, i) => t.el.classList.toggle("selected", i === this.selectedTile));
    const t = this.tiles[this.selectedTile];
    if (t?.deviceId && this.app.activeDeviceId !== t.deviceId) {
      this.app.setActiveDevice(t.deviceId);
    }
    this._updateSelectedInfo();
  }

  _updateSelectedInfo() {
    const t = this.tiles[this.selectedTile];
    if (!t) return;
    if (t.deviceId) {
      this.selectedInfoEl.textContent = `Tile #${t.index + 1}: ${this._deviceLabel(t.deviceId, t.channel)}`;
      document.getElementById("btnTileRecord").textContent = t.recording ? "⏹ Stop Record" : "⏺ Start Record";
    } else {
      this.selectedInfoEl.textContent = `Tile #${t.index + 1} (Idle)`;
      document.getElementById("btnTileRecord").textContent = "⏺ Start Record";
    }
  }

  _nextGridSizeFor(needed) {
    if (needed <= 1) return 1;
    if (needed <= 4) return 4;
    if (needed <= 9) return 9;
    return 16;
  }

  /**
   * Open a camera channel in sequence:
   *  - If already playing in a tile, focus that tile.
   *  - Otherwise place into the first empty tile (#1, #2, #3...).
   *  - If all current tiles are busy and < 16, auto-expand the grid without stopping active cameras.
   */
  openChannelSequential(deviceId, channel) {
    const existing = this.tiles.findIndex((t) => t.deviceId === deviceId && t.channel === channel);
    if (existing >= 0) {
      this.selectTile(existing);
      return;
    }

    let target = this.tiles.findIndex((t) => !t.deviceId);
    if (target < 0) {
      const nextGrid = this._nextGridSizeFor(this.tiles.length + 1);
      if (nextGrid > this.gridSize) {
        this.setGrid(nextGrid, true);
        target = this.tiles.findIndex((t) => !t.deviceId);
      } else {
        target = this.selectedTile;
      }
    }
    this.playChannel(deviceId, channel, target);
    this.selectTile(target);
  }

  playChannel(deviceId, channel, tileIndex = null, opts = {}) {
    const idx = tileIndex !== null ? tileIndex : this.selectedTile;
    const tile = this.tiles[idx];
    if (!tile) return;

    this.stopTile(idx);
    const stream = opts.stream || this.streamSelect.value;
    const mode = opts.mode || this.modeSelect.value;
    const label = this._deviceLabel(deviceId, channel);
    const url = authWsUrl(
      `${wsOrigin()}/ws/live/${deviceId}/${channel}?stream=${encodeURIComponent(stream)}&mode=${encodeURIComponent(mode)}`
    );

    tile.deviceId = deviceId;
    tile.channel = channel;
    tile.stream = stream;
    tile.mode = mode;
    tile.badge.textContent = `#${idx + 1} ${label} — Connecting...`;
    tile.player = new StreamPlayer(tile.mediaWrap, {
      mode,
      onStatus: (status) => {
        tile.badge.textContent = `#${idx + 1} ${label} — ${status}`;
      },
    });
    tile.player.connect(url);
    this._updateSelectedInfo();
  }

  playAllChannels() {
    const devices = this.app.devices || [];
    if (!devices.length) {
      this.app.toast("Add at least one camera/DVR first.");
      return;
    }

    // Build ordered list of (deviceId, channel) across all online cameras first,
    // or all saved cameras if none are connected yet.
    const online = devices.filter((d) => d.connected);
    const sourceList = online.length > 0 ? online : devices;
    const pairs = [];
    for (const dev of sourceList) {
      const chCount = Math.max(1, dev.channels || 1);
      for (let ch = 0; ch < chCount; ch++) {
        pairs.push({ deviceId: dev.id, channel: ch });
      }
    }

    const neededGrid = this._nextGridSizeFor(pairs.length);
    if (neededGrid > this.gridSize) {
      this.setGrid(neededGrid, false);
    } else {
      this.stopAll();
    }

    const count = Math.min(pairs.length, this.tiles.length);
    for (let i = 0; i < count; i++) {
      this.playChannel(pairs[i].deviceId, pairs[i].channel, i);
    }
    this.selectTile(0);
  }

  stopTile(idx) {
    const tile = this.tiles[idx];
    if (!tile) return;
    if (tile.player) {
      tile.player.stop();
      tile.player = null;
    }
    tile.deviceId = null;
    tile.stream = null;
    tile.mode = null;
    tile.recording = false;
    tile.badge.textContent = `Tile #${idx + 1}`;
    tile.mediaWrap.innerHTML = `<div class="tile-empty">Tile #${idx + 1}<br/>Click a camera on the left</div>`;
    this._updateSelectedInfo();
  }

  stopAll() {
    for (let i = 0; i < this.tiles.length; i++) {
      this.stopTile(i);
    }
  }

  _startPtzHold(command) {
    if (this._ptzRepeatTimer) {
      clearInterval(this._ptzRepeatTimer);
      this._ptzRepeatTimer = null;
    }
    this._ptzActiveCmd = command;
    this._ptzStartedAt = Date.now();
    this._sendPtz(command, false);
    if (command !== "reset") {
      this._ptzRepeatTimer = setInterval(() => {
        if (this._ptzActiveCmd === command) {
          this._sendPtz(command, false);
        }
      }, 450);
    }
  }

  _stopPtzHold(command) {
    if (this._ptzActiveCmd !== command) return;
    this._ptzActiveCmd = null;
    if (this._ptzRepeatTimer) {
      clearInterval(this._ptzRepeatTimer);
      this._ptzRepeatTimer = null;
    }
    if (command === "reset") return;
    const elapsed = Date.now() - this._ptzStartedAt;
    const delay = Math.max(0, 350 - elapsed);
    setTimeout(() => this._sendPtz(command, true), delay);
  }

  _mapPtzDirection(command) {
    const invX = document.getElementById("ptzInvertX")?.checked ?? true;
    const invY = document.getElementById("ptzInvertY")?.checked ?? false;
    const swapX = {
      left: "right",
      right: "left",
      left_up: "right_up",
      right_up: "left_up",
      left_down: "right_down",
      right_down: "left_down",
    };
    const swapY = {
      up: "down",
      down: "up",
      left_up: "left_down",
      left_down: "left_up",
      right_up: "right_down",
      right_down: "right_up",
    };
    let mapped = command;
    if (invX && swapX[mapped]) mapped = swapX[mapped];
    if (invY && swapY[mapped]) mapped = swapY[mapped];
    return mapped;
  }

  async _sendPtz(command, stop = false, preset = -1) {
    const tile = this.tiles[this.selectedTile];
    const dev = this.app.getActiveDevice();
    const deviceId = tile?.deviceId || dev?.id;
    const channel = tile?.deviceId ? tile.channel : 0;
    if (!deviceId) {
      this.app.toast("No active device for PTZ.");
      return;
    }
    const mappedCmd = this._mapPtzDirection(command);
    const step = Number(document.getElementById("ptzSpeed").value || 4);
    try {
      await api.sendPtz(deviceId, channel, { command: mappedCmd, step, preset, stop });
    } catch (err) {
      this.app.toast(`PTZ error: ${err.message}`);
    }
  }

  async takeSnapshot() {
    const tile = this.tiles[this.selectedTile];
    const dev = this.app.getActiveDevice();
    const deviceId = tile?.deviceId || dev?.id;
    const channel = tile?.deviceId ? tile.channel : 0;
    if (!deviceId) {
      this.app.toast("Select a camera first.");
      return;
    }
    try {
      const res = await fetch(`/api/live/${deviceId}/${channel}/snapshot?stream=${this.streamSelect.value}&save=true`, {
        method: "POST",
      });
      if (!res.ok) throw new Error(await res.text());
      const blob = await res.blob();
      const savedPath = res.headers.get("X-Saved-Path") || "snapshot.jpg";
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `snapshot_ch${channel + 1}.jpg`;
      a.click();
      URL.revokeObjectURL(url);
      this.app.toast(`Snapshot saved: ${savedPath}`);
    } catch (err) {
      this.app.toast(`Snapshot failed: ${err.message}`);
    }
  }

  async toggleRecord() {
    const tile = this.tiles[this.selectedTile];
    if (!tile || !tile.deviceId) {
      this.app.toast("Start a live stream on the selected tile first.");
      return;
    }
    try {
      if (!tile.recording) {
        const rsp = await api.startRecord(tile.deviceId, tile.channel);
        tile.recording = true;
        this.app.toast(`Recording started: ${rsp.filename}`);
      } else {
        const rsp = await api.stopRecord(tile.deviceId, tile.channel);
        tile.recording = false;
        this.app.toast(`Recording saved: ${rsp.file_path || rsp.filename}`);
      }
      this._updateSelectedInfo();
    } catch (err) {
      this.app.toast(`Recording error: ${err.message}`);
    }
  }

  async toggleListen() {
    const btn = document.getElementById("btnListenToggle");
    const statusEl = document.getElementById("talkStatus");
    if (this.listenWs) {
      this._stopListen();
      btn.textContent = "🔊 Listen (Camera Audio)";
      statusEl.textContent = "Audio idle";
      return;
    }

    const tile = this.tiles[this.selectedTile];
    const dev = this.app.getActiveDevice();
    const deviceId = tile?.deviceId || dev?.id;
    const channel = tile?.deviceId ? tile.channel : 0;
    if (!deviceId) {
      this.app.toast("Start a live stream first to listen to camera audio.");
      return;
    }

    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      await ctx.resume();
      this.listenCtx = ctx;
      this.listenNextTime = ctx.currentTime + 0.05;

      const ws = new WebSocket(authWsUrl(`${wsOrigin()}/ws/audio/${deviceId}/${channel}`));
      ws.binaryType = "arraybuffer";
      this.listenWs = ws;

      ws.onopen = () => {
        btn.textContent = "🔇 Mute Camera Audio";
        statusEl.textContent = "Listening to camera (8kHz G.711A)...";
      };
      ws.onmessage = (evt) => {
        if (typeof evt.data === "string" || !this.listenCtx) return;
        const int16 = new Int16Array(evt.data);
        if (!int16.length) return;
        const buf = this.listenCtx.createBuffer(1, int16.length, 8000);
        const ch = buf.getChannelData(0);
        for (let i = 0; i < int16.length; i++) {
          ch[i] = int16[i] / 32768;
        }
        const src = this.listenCtx.createBufferSource();
        src.buffer = buf;
        src.connect(this.listenCtx.destination);
        const now = this.listenCtx.currentTime;
        if (this.listenNextTime < now || this.listenNextTime > now + 0.5) {
          this.listenNextTime = now + 0.03;
        }
        src.start(this.listenNextTime);
        this.listenNextTime += buf.duration;
      };
      ws.onclose = () => {
        this._stopListen();
        btn.textContent = "🔊 Listen (Camera Audio)";
        statusEl.textContent = "Audio idle";
      };
    } catch (err) {
      this._stopListen();
      this.app.toast(`Listen error: ${err.message}`);
    }
  }

  _stopListen() {
    if (this.listenWs) {
      try { this.listenWs.close(); } catch {}
      this.listenWs = null;
    }
    if (this.listenCtx) {
      try { this.listenCtx.close(); } catch {}
      this.listenCtx = null;
    }
  }

  _downsampleTo8kInt16(floatSamples, inputRate) {
    if (inputRate <= 8000) {
      const out = new Int16Array(floatSamples.length);
      for (let i = 0; i < floatSamples.length; i++) {
        const s = Math.max(-1, Math.min(1, floatSamples[i]));
        out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
      }
      return out;
    }
    const ratio = inputRate / 8000;
    const outLen = Math.floor(floatSamples.length / ratio);
    const out = new Int16Array(outLen);
    for (let i = 0; i < outLen; i++) {
      const start = Math.floor(i * ratio);
      const end = Math.min(floatSamples.length, Math.floor((i + 1) * ratio));
      let sum = 0;
      let cnt = 0;
      for (let j = start; j < end; j++) {
        sum += floatSamples[j];
        cnt++;
      }
      const avg = cnt > 0 ? sum / cnt : 0;
      const s = Math.max(-1, Math.min(1, avg));
      out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    return out;
  }

  async toggleTalk() {
    const statusEl = document.getElementById("talkStatus");
    const btn = document.getElementById("btnTalkToggle");
    if (this.talkWs) {
      this._stopTalk();
      statusEl.textContent = "Audio idle";
      btn.textContent = "🎤 Start Two-Way Talk";
      return;
    }

    const dev = this.app.getActiveDevice();
    if (!dev) {
      this.app.toast("Select a device first.");
      return;
    }

    try {
      if (!navigator.mediaDevices?.getUserMedia) {
        throw new Error("Microphone API requires http://127.0.0.1 or https://");
      }
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 },
      });
      this.talkStream = stream;
      const ws = new WebSocket(authWsUrl(`${wsOrigin()}/ws/talk/${dev.id}`));
      ws.binaryType = "arraybuffer";
      this.talkWs = ws;

      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      await ctx.resume();
      this.talkCtx = ctx;
      const source = ctx.createMediaStreamSource(stream);
      const processor = ctx.createScriptProcessor(2048, 1, 1);

      processor.onaudioprocess = (e) => {
        if (!this.talkWs || this.talkWs.readyState !== WebSocket.OPEN) return;
        const floatSamples = e.inputBuffer.getChannelData(0);
        const pcm16 = this._downsampleTo8kInt16(floatSamples, ctx.sampleRate);
        if (pcm16.length > 0) {
          this.talkWs.send(pcm16.buffer);
        }
      };

      // Route through zero-gain node so browser runs audio callback without mic feedback loop
      const silentGain = ctx.createGain();
      silentGain.gain.value = 0;
      source.connect(processor);
      processor.connect(silentGain);
      silentGain.connect(ctx.destination);

      ws.onopen = () => {
        statusEl.textContent = `Transmitting G.711A 8kHz (mic ${ctx.sampleRate}Hz)...`;
        btn.textContent = "⏹ Stop Two-Way Talk";
      };
      ws.onmessage = (evt) => {
        if (typeof evt.data === "string") {
          try {
            const msg = JSON.parse(evt.data);
            if (msg.error) this.app.toast(`Talk error: ${msg.error}`);
          } catch {}
        }
      };
      ws.onclose = () => {
        this._stopTalk();
        statusEl.textContent = "Audio idle";
        btn.textContent = "🎤 Start Two-Way Talk";
      };
    } catch (err) {
      this._stopTalk();
      this.app.toast(`Microphone/Talk error: ${err.message}`);
    }
  }

  _stopTalk() {
    if (this.talkWs) {
      try { this.talkWs.close(); } catch {}
      this.talkWs = null;
    }
    if (this.talkCtx) {
      try { this.talkCtx.close(); } catch {}
      this.talkCtx = null;
    }
    if (this.talkStream) {
      this.talkStream.getTracks().forEach((t) => t.stop());
      this.talkStream = null;
    }
  }
}
