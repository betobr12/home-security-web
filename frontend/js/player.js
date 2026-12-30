/**
 * Browser Video Player supporting low-latency MSE fragmented MP4 and MJPEG fallback.
 */

export class StreamPlayer {
  constructor(containerEl, { mode = "fmp4", onStatus = null } = {}) {
    this.container = containerEl;
    this.mode = mode;
    this.onStatus = onStatus;
    this.ws = null;
    this.mediaSource = null;
    this.sourceBuffer = null;
    this.queue = [];
    this.videoEl = null;
    this.imgEl = null;
    this.lastBlobUrl = null;
    this.zoom = 1;
    this.active = false;
    this._wsUrl = null;
    this._eof = false;
    this._reconnectTimer = null;
    this._mseFailCount = 0;
  }

  setZoom(factor) {
    this.zoom = factor;
    const target = this.videoEl || this.imgEl;
    if (target) {
      target.style.transform = `scale(${factor})`;
    }
  }

  connect(wsUrl) {
    this.stop();
    this.active = true;
    this._eof = false;
    this._wsUrl = wsUrl;
    this.container.innerHTML = "";

    const useMse = this.mode === "fmp4" && "MediaSource" in window;
    if (useMse) {
      this._initMse(wsUrl);
    } else {
      this._initMjpeg(wsUrl);
    }
  }

  sendControl(obj) {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(obj));
    }
  }

  _initMse(wsUrl) {
    const video = document.createElement("video");
    video.autoplay = true;
    video.muted = true;
    video.playsInline = true;
    video.style.transform = `scale(${this.zoom})`;
    this.videoEl = video;
    this.container.appendChild(video);

    const ms = new MediaSource();
    this.mediaSource = ms;
    video.src = URL.createObjectURL(ms);

    video.addEventListener("error", () => {
      if (this.active) {
        this.queue.length = 0;
        this._recoverMse("Video decode error");
      }
    });

    ms.addEventListener("sourceopen", () => {
      if (!this.active) return;
      const codecs = [
        'video/mp4; codecs="avc1.640029"',
        'video/mp4; codecs="avc1.4D4029"',
        'video/mp4; codecs="avc1.42E029"',
        'video/mp4; codecs="avc1.42E01F"',
        'video/mp4; codecs="avc1.42E01E"',
      ];
      const mime = codecs.find((c) => MediaSource.isTypeSupported(c)) || 'video/mp4; codecs="avc1.640029"';
      try {
        this.sourceBuffer = ms.addSourceBuffer(mime);
        this.sourceBuffer.mode = "segments";
        this.sourceBuffer.addEventListener("updateend", () => {
          this._syncLiveEdge();
          this._flushQueue();
        });
        this.sourceBuffer.addEventListener("error", () => {
          this.queue.length = 0;
          this._recoverMse("MSE buffer error");
        });
      } catch (err) {
        this._recoverMse(`MSE init error: ${err.message}`);
        return;
      }
      this._openSocket(wsUrl, "fmp4");
    });
  }

  _initMjpeg(wsUrl) {
    const img = document.createElement("img");
    img.alt = "Camera Stream";
    img.style.transform = `scale(${this.zoom})`;
    this.imgEl = img;
    this.container.appendChild(img);
    this._openSocket(wsUrl, "mjpeg");
  }

  _openSocket(wsUrl, mode) {
    const ws = new WebSocket(wsUrl);
    ws.binaryType = "arraybuffer";
    this.ws = ws;

    ws.onopen = () => this._emitStatus("Connected");
    ws.onclose = () => {
      if (this.active && !this._eof && this._wsUrl) {
        this._emitStatus("Reconnecting...");
        clearTimeout(this._reconnectTimer);
        const url = this._wsUrl;
        this._reconnectTimer = setTimeout(() => {
          if (this.active) this.connect(url);
        }, 1500);
      } else {
        this._emitStatus("Stopped");
      }
    };
    ws.onerror = () => this._emitStatus("Stream error");

    ws.onmessage = (evt) => {
      if (!this.active) return;
      if (typeof evt.data === "string") {
        try {
          const msg = JSON.parse(evt.data);
          if (msg.error) this._emitStatus(`Error: ${msg.error}`);
          if (msg.type === "eof") {
            this._eof = true;
            this._emitStatus("Playback finished");
          }
        } catch {
          // ignore
        }
        return;
      }

      if (mode === "mjpeg") {
        const blob = new Blob([evt.data], { type: "image/jpeg" });
        const url = URL.createObjectURL(blob);
        if (this.imgEl) this.imgEl.src = url;
        if (this.lastBlobUrl) URL.revokeObjectURL(this.lastBlobUrl);
        this.lastBlobUrl = url;
        return;
      }

      // Append fMP4 chunk into MSE queue
      const chunk = new Uint8Array(evt.data);
      this.queue.push(chunk);
      this._flushQueue();
    };
  }

  _syncLiveEdge() {
    if (!this.videoEl || this.videoEl.buffered.length === 0) return;
    if (!this.videoEl.error) this._mseFailCount = 0;
    const start = this.videoEl.buffered.start(0);
    const end = this.videoEl.buffered.end(this.videoEl.buffered.length - 1);
    if (this.videoEl.currentTime < start || end - this.videoEl.currentTime > 2.5) {
      this.videoEl.currentTime = Math.max(start, end - 0.25);
    }
    if (this.videoEl.paused) {
      this.videoEl.play().catch(() => {});
    }
  }

  _recoverMse(reason) {
    if (!this.active || !this._wsUrl) return;
    this._mseFailCount += 1;
    let nextUrl = this._wsUrl;
    if (this._mseFailCount >= 2 && nextUrl.includes("mode=fmp4")) {
      // Automatic fallback to MJPEG if browser MediaSource cannot decode this stream
      nextUrl = nextUrl.replace("mode=fmp4", "mode=mjpeg");
      this.mode = "mjpeg";
      this._emitStatus("Switching to MJPEG...");
    } else {
      this._emitStatus(`${reason} — recovering...`);
    }
    clearTimeout(this._reconnectTimer);
    this._reconnectTimer = setTimeout(() => {
      if (this.active) this.connect(nextUrl);
    }, 600);
  }

  _flushQueue() {
    if (!this.sourceBuffer || this.sourceBuffer.updating || this.queue.length === 0) return;
    if (!this.mediaSource || this.mediaSource.readyState !== "open") return;
    if (this.videoEl && this.videoEl.error) {
      this.queue.length = 0;
      this._recoverMse("MSE decode error");
      return;
    }
    const chunk = this.queue.shift();
    try {
      this.sourceBuffer.appendBuffer(chunk);
    } catch (err) {
      this.queue.length = 0;
      this._recoverMse(`MSE error: ${err.message}`);
    }
  }

  _emitStatus(text) {
    if (this.onStatus) this.onStatus(text);
  }

  stop() {
    this.active = false;
    this._eof = true;
    clearTimeout(this._reconnectTimer);
    this._reconnectTimer = null;
    this.queue = [];
    if (this.ws) {
      try { this.ws.close(); } catch {}
      this.ws = null;
    }
    if (this.lastBlobUrl) {
      URL.revokeObjectURL(this.lastBlobUrl);
      this.lastBlobUrl = null;
    }
    if (this.videoEl && this.videoEl.src) {
      URL.revokeObjectURL(this.videoEl.src);
    }
    this.mediaSource = null;
    this.sourceBuffer = null;
    this.videoEl = null;
    this.imgEl = null;
  }
}
