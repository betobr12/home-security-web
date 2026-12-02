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

    document.getElementById("btnAlarmSubscribe").addEventListener("click", () => this.subscribeAlarms());
    document.getElementById("btnAlarmUnsubscribe").addEventListener("click", () => this.unsubscribeAlarms());
    document.getElementById("btnBridgeTest").addEventListener("click", () => this.testBridge());
    document.getElementById("btnDebugClear").addEventListener("click", () => {
      this.debugFeed.innerHTML = "";
    });

    this.connectDebugStream();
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

  subscribeAlarms() {
    const dev = this.app.getActiveDevice();
    if (!dev) {
      this.app.toast("Select a camera/DVR first.");
      return;
    }
    this.unsubscribeAlarms();
    const ws = new WebSocket(authWsUrl(`${wsOrigin()}/ws/alarms/${dev.id}`));
    this.alarmWs = ws;
    ws.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg.type === "subscribed") {
          this._appendLog(this.alarmFeed, "[SUBSCRIBED]", `Listening for alarms on ${dev.name}`);
        } else if (msg.type === "alarm") {
          this._appendLog(this.alarmFeed, `[ALARM ${new Date().toLocaleTimeString()}]`, JSON.stringify(msg.data));
        } else if (msg.error) {
          this._appendLog(this.alarmFeed, "[ERROR]", msg.error);
        }
      } catch {
        // ignore
      }
    };
    ws.onclose = () => {
      this.alarmWs = null;
    };
  }

  unsubscribeAlarms() {
    if (this.alarmWs) {
      try { this.alarmWs.close(); } catch {}
      this.alarmWs = null;
      this._appendLog(this.alarmFeed, "[STOPPED]", "Alarm feed closed.");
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
