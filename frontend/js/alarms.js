/**
 * Real-time Alarm Feed & Live DVRIP / /Cmd-WebLocalCtrl Protocol Inspector.
 */

import { api, authWsUrl, wsOrigin } from "./api.js";

export class AlarmsDebugController {
  constructor(app) {
    this.app = app;
    this.alarmWs = null;
    this.debugWs = null;
    this.alarmFeed = document.getElementById("alarmFeed");
    this.debugFeed = document.getElementById("debugFeed");

    document.getElementById("btnAlarmSubscribeAll").addEventListener("click", () => this.subscribeAllAlarms());
    document.getElementById("btnAlarmSubscribe").addEventListener("click", () => this.subscribeAlarms());
    document.getElementById("btnAlarmUnsubscribe").addEventListener("click", () => this.unsubscribeAlarms());
    document.getElementById("btnBridgeTest").addEventListener("click", () => this.testBridge());
    document.getElementById("btnDebugClear").addEventListener("click", () => {
      this.debugFeed.innerHTML = "";
    });
  }

  connectDebugStream() {
    if (this.debugWs) return;
    const ws = new WebSocket(authWsUrl(`${wsOrigin()}/ws/debug`));
    this.debugWs = ws;
    ws.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        this._appendLog(
          this.debugFeed,
          `${msg.ts || ""} [${msg.protocol || "sys"}:${msg.direction || ""}]`,
          JSON.stringify(msg.detail ?? msg)
        );
      } catch {
        // ignore
      }
    };
    ws.onclose = () => {
      this.debugWs = null;
    };
  }

  _attachAlarmSocket(ws) {
    this.alarmWs = ws;
    ws.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg.type === "subscribed") {
          this._appendLog(
            this.alarmFeed,
            "[SUBSCRIBED]",
            `Listening for alarms on ${msg.device_name || msg.device_id} (waiting for motion/alarm events...)`
          );
        } else if (msg.type === "info") {
          this._appendLog(this.alarmFeed, "[INFO]", msg.message || "");
        } else if (msg.type === "alarm") {
          const info = msg.data?.AlarmInfo || msg.data || {};
          const ev = info.Event || "Alarm";
          const st = info.Status || "";
          const ch = info.Channel !== undefined ? `CH ${Number(info.Channel) + 1}` : "";
          const summary = `${msg.device_name || msg.device_id} ${ch} — ${ev} ${st}`.trim();
          this._appendLog(
            this.alarmFeed,
            `[ALARM ${new Date().toLocaleTimeString()}]`,
            `${summary} | ${JSON.stringify(msg.data)}`
          );
        } else if (msg.error || msg.type === "error") {
          this._appendLog(this.alarmFeed, "[ERROR]", msg.error || JSON.stringify(msg));
        }
      } catch {
        // ignore
      }
    };
    ws.onerror = () => {
      this._appendLog(this.alarmFeed, "[ERROR]", "Alarm WebSocket connection error.");
    };
    ws.onclose = (evt) => {
      if (evt.code === 4401 || evt.code === 4403) {
        this._appendLog(this.alarmFeed, "[AUTH]", "Authentication required to subscribe to alarms.");
      }
      this.alarmWs = null;
    };
  }

  subscribeAllAlarms() {
    const hasOnline = (this.app.devices || []).some((d) => d.connected);
    if (!hasOnline) {
      this._appendLog(this.alarmFeed, "[INFO]", "No connected cameras. Connect a camera first.");
      return;
    }
    this.unsubscribeAlarms(false);
    const ws = new WebSocket(authWsUrl(`${wsOrigin()}/ws/alarms`));
    this._attachAlarmSocket(ws);
  }

  subscribeAlarms() {
    const dev = this.app.getActiveDevice();
    if (!dev) {
      this.app.toast("Select a camera/DVR first.");
      return;
    }
    this.unsubscribeAlarms(false);
    const ws = new WebSocket(authWsUrl(`${wsOrigin()}/ws/alarms/${dev.id}`));
    this._attachAlarmSocket(ws);
  }

  unsubscribeAlarms(logStop = true) {
    if (this.alarmWs) {
      try { this.alarmWs.close(); } catch {}
      this.alarmWs = null;
      if (logStop) {
        this._appendLog(this.alarmFeed, "[STOPPED]", "Alarm feed closed.");
      }
    }
  }

  async testBridge() {
    try {
      const rsp = await api.testBridge();
      this.app.toast(`Bridge OK! Version=${rsp.Version}, ExeVersion=${rsp.ExeVersion}, Ret=${rsp.Ret}`);
    } catch (err) {
      this.app.toast(`Bridge test failed: ${err.message}`);
    }
  }

  _appendLog(container, tag, text) {
    const row = document.createElement("div");
    row.className = "log-row";
    row.innerHTML = `<span class="tag"></span><span class="body"></span>`;
    row.querySelector(".tag").textContent = tag;
    row.querySelector(".body").textContent = text;
    container.appendChild(row);
    while (container.children.length > 250) {
      container.removeChild(container.firstChild);
    }
    container.scrollTop = container.scrollHeight;
  }
}
