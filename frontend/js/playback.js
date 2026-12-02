/**
 * Playback controller: search DVR recordings, 24h color-coded timeline canvas, stream playback & MP4 clip download.
 */

import { api, authWsUrl, wsOrigin } from "./api.js";
import { StreamPlayer } from "./player.js";

export class PlaybackController {
  constructor(app) {
    this.app = app;
    this.files = [];
    this.player = null;

    this.devSelect = document.getElementById("pbDeviceSelect");
    this.dateInput = document.getElementById("pbDate");
    this.modeSelect = document.getElementById("pbMode");
    this.fileListEl = document.getElementById("pbFileList");
    this.playerWrap = document.getElementById("pbPlayerWrap");
    this.canvas = document.getElementById("pbTimeline");

    // Default date = today
    this.dateInput.value = new Date().toISOString().slice(0, 10);

    this.devSelect.addEventListener("change", () => {
      const id = this.devSelect.value;
      if (id) this.app.setActiveDevice(id);
    });
    document.getElementById("btnPbSearch").addEventListener("click", () => this.search());
    document.getElementById("btnPbPause").addEventListener("click", () => this.sendControl("Pause"));
    document.getElementById("btnPbResume").addEventListener("click", () => this.sendControl("Continue"));
    document.getElementById("btnPbStop").addEventListener("click", () => this.stop());

    this.canvas.addEventListener("click", (e) => this._onTimelineClick(e));
    window.addEventListener("resize", () => this.drawTimeline());
    this.drawTimeline();
  }

  syncDeviceList(devices, activeId) {
    this.devSelect.innerHTML = "";
    if (!devices.length) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "No cameras added";
      this.devSelect.appendChild(opt);
      return;
    }
    for (const d of devices) {
      const opt = document.createElement("option");
      opt.value = d.id;
      opt.textContent = `${d.name} (${d.host})${d.connected ? " ●" : ""}`;
      if (d.id === activeId) opt.selected = true;
      this.devSelect.appendChild(opt);
    }
  }

  async search() {
    const dev = this.app.getActiveDevice();
    if (!dev) {
      this.app.toast("Select a camera/DVR first.");
      return;
    }
    const ch = 0;
    const day = this.dateInput.value || new Date().toISOString().slice(0, 10);
    const startTime = `${day} 00:00:00`;
    const endTime = `${day} 23:59:59`;

    this.fileListEl.innerHTML = `<div class="empty-hint">Searching recordings...</div>`;
    try {
      const rsp = await api.searchFiles(dev.id, ch, startTime, endTime);
      this.files = rsp.files || [];
      this.renderFiles(dev.id, ch);
      this.drawTimeline();
      this.app.toast(`Found ${this.files.length} recording segment(s).`);
    } catch (err) {
      this.fileListEl.innerHTML = `<div class="empty-hint">Error: ${err.message}</div>`;
      this.app.toast(`Search failed: ${err.message}`);
    }
  }

  renderFiles(deviceId, channel) {
    if (!this.files.length) {
      this.fileListEl.innerHTML = `<div class="empty-hint">No recordings found for this date.</div>`;
      return;
    }
    this.fileListEl.innerHTML = "";
    for (const f of this.files) {
      const item = document.createElement("div");
      item.className = "file-item";
      const begin = f.BeginTime || "";
      const end = f.EndTime || "";
      const fname = f.FileName || "";
      const isMotion = fname.includes("[M]") || fname.includes("[A]");
      item.innerHTML = `
        <div><strong>${begin.slice(11)} → ${end.slice(11)}</strong> ${isMotion ? '<span class="badge">Motion/Alarm</span>' : ""}</div>
        <div class="mini-label">${fname}</div>
        <div class="file-item-actions">
          <button class="btn btn-sm btn-primary btn-play">▶ Play</button>
          <button class="btn btn-sm btn-secondary btn-dl">⬇ Download MP4</button>
        </div>
      `;
      item.querySelector(".btn-play").addEventListener("click", () => {
        this.playSegment(deviceId, channel, begin, end, fname);
      });
      item.querySelector(".btn-dl").addEventListener("click", () => {
        this.downloadSegment(deviceId, channel, begin, end, fname);
      });
      this.fileListEl.appendChild(item);
    }
  }

  playSegment(deviceId, channel, startTime, endTime, filename = "") {
    this.stop();
    const mode = this.modeSelect.value;
    const q = new URLSearchParams({
      channel: String(channel),
      start_time: startTime,
      end_time: endTime,
      filename,
      mode,
    });
    const url = authWsUrl(`${wsOrigin()}/ws/playback/${deviceId}?${q.toString()}`);
    this.player = new StreamPlayer(this.playerWrap, {
      mode,
      onStatus: (s) => this.app.toast(`Playback: ${s}`),
    });
    this.player.connect(url);
  }

  async downloadSegment(deviceId, channel, startTime, endTime, filename = "") {
    const q = new URLSearchParams({
      channel: String(channel),
      start_time: startTime,
      end_time: endTime,
      filename,
    });
    this.app.toast("Downloading & remuxing clip to MP4...");
    try {
      const res = await fetch(`/api/playback/${deviceId}/download?${q.toString()}`, { method: "POST" });
      if (!res.ok) throw new Error(await res.text());
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `clip_ch${channel + 1}_${startTime.replace(/[: ]/g, "_")}.mp4`;
      a.click();
      URL.revokeObjectURL(url);
      this.app.toast("MP4 clip downloaded.");
    } catch (err) {
      this.app.toast(`Download failed: ${err.message}`);
    }
  }

  sendControl(action) {
    if (this.player) {
      this.player.sendControl({ action });
    }
  }

  stop() {
    if (this.player) {
      this.player.stop();
      this.player = null;
    }
    this.playerWrap.innerHTML = `<div class="empty-hint">Select a recording segment to play</div>`;
  }

  _timeToSeconds(ts) {
    const part = (ts || "").split(" ")[1] || "00:00:00";
    const [h, m, s] = part.split(":").map(Number);
    return (h || 0) * 3600 + (m || 0) * 60 + (s || 0);
  }

  drawTimeline() {
    const canvas = this.canvas;
    const width = canvas.parentElement?.clientWidth ? canvas.parentElement.clientWidth - 20 : 600;
    canvas.width = Math.max(300, width);
    const ctx = canvas.getContext("2d");
    const h = canvas.height;

    ctx.fillStyle = "#0b1017";
    ctx.fillRect(0, 0, canvas.width, h);

    // Draw recorded segments (green = normal, red = motion/alarm)
    for (const f of this.files) {
      const s1 = this._timeToSeconds(f.BeginTime);
      const s2 = Math.max(s1 + 30, this._timeToSeconds(f.EndTime));
      const x1 = (s1 / 86400) * canvas.width;
      const x2 = (s2 / 86400) * canvas.width;
      const fname = f.FileName || "";
      ctx.fillStyle = fname.includes("[M]") || fname.includes("[A]") ? "#ef4444" : "#22c55e";
      ctx.fillRect(x1, 10, Math.max(2, x2 - x1), 24);
    }

    // Hour ticks (0..24)
    ctx.strokeStyle = "#334155";
    ctx.fillStyle = "#94a3b8";
    ctx.font = "10px monospace";
    for (let hr = 0; hr <= 24; hr += 2) {
      const x = (hr / 24) * canvas.width;
      ctx.beginPath();
      ctx.moveTo(x, 36);
      ctx.lineTo(x, 44);
      ctx.stroke();
      if (hr < 24) ctx.fillText(`${String(hr).padStart(2, "0")}:00`, x + 2, 54);
    }
  }

  _onTimelineClick(evt) {
    if (!this.files.length) return;
    const rect = this.canvas.getBoundingClientRect();
    const sec = ((evt.clientX - rect.left) / rect.width) * 86400;
    const dev = this.app.getActiveDevice();
    if (!dev) return;
    const ch = 0;

    // Find segment containing clicked timestamp, or nearest segment
    let match = this.files.find(
      (f) => sec >= this._timeToSeconds(f.BeginTime) && sec <= this._timeToSeconds(f.EndTime)
    );
    if (!match) match = this.files[0];
    this.playSegment(dev.id, ch, match.BeginTime, match.EndTime, match.FileName || "");
  }
}
