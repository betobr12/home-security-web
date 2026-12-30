/**
 * Main application entrypoint for VideoPlayTool Linux.
 */

import { api, getAuthToken, setAuthToken } from "./api.js";
import { AlarmsDebugController } from "./alarms.js";
import { ConfigController } from "./config.js";
import { LiveController } from "./live.js";
import { PlaybackController } from "./playback.js";
import { UsersController } from "./users.js";

const I18N = {
  en: {
    tab_live: "Live View",
    tab_playback: "Playback",
    tab_config: "Configuration",
    tab_alarms: "Alarms & Debug",
    tab_users: "Users & Profile",
    devices_title: "Devices",
    btn_scan: "Scan LAN",
    btn_add: "+ Add",
    no_devices: 'No cameras added yet. Click "+ Add" or "Scan LAN".',
    selected_device: "Active Device",
    grid_label: "Grid:",
    stream_label: "Stream:",
    player_mode: "Mode:",
    btn_play_all: "Play All",
    btn_stop_all: "Stop All",
    ptz_title: "PTZ & Audio",
    btn_talk_start: "🎤 Start Two-Way Talk",
    btn_snapshot: "📷 Snapshot",
    btn_record: "⏺ Start Record",
    channel_label: "Channel:",
    date_label: "Date:",
    btn_search: "Search Recordings",
    timeline_24h: "24h Timeline",
    recordings_list: "Recorded Segments",
    btn_load_sys: "Load Device Info",
    btn_reboot: "Reboot Device",
  },
  pt: {
    tab_live: "Ao Vivo",
    tab_playback: "Reprodução",
    tab_config: "Configuração",
    tab_alarms: "Alarmes e Debug",
    tab_users: "Usuários e Perfil",
    devices_title: "Dispositivos",
    btn_scan: "Buscar Rede",
    btn_add: "+ Adicionar",
    no_devices: 'Nenhuma câmera cadastrada. Clique em "+ Adicionar" ou "Buscar Rede".',
    selected_device: "Dispositivo Ativo",
    grid_label: "Grade:",
    stream_label: "Stream:",
    player_mode: "Modo:",
    btn_play_all: "Abrir Todos",
    btn_stop_all: "Parar Todos",
    ptz_title: "PTZ e Áudio",
    btn_talk_start: "🎤 Falar (Áudio Bidirecional)",
    btn_snapshot: "📷 Capturar Foto",
    btn_record: "⏺ Gravar MP4",
    channel_label: "Canal:",
    date_label: "Data:",
    btn_search: "Buscar Gravações",
    timeline_24h: "Linha do Tempo 24h",
    recordings_list: "Gravações Encontradas",
    btn_load_sys: "Carregar Info",
    btn_reboot: "Reiniciar Câmera",
  },
};

class VideoPlayToolApp {
  constructor() {
    this.devices = [];
    this.activeDeviceId = null;
    this.toastTimer = null;

    this.live = new LiveController(this);
    this.playback = new PlaybackController(this);
    this.config = new ConfigController(this);
    this.alarms = new AlarmsDebugController(this);
    this.users = new UsersController(this);

    this._bindTopbar();
    this._bindModals();
    this._bindAuth();
    this.initApp();
  }

  async initApp() {
    await this.refreshHealth();
    try {
      const auth = await api.authStatus();
      if (auth.auth_enabled) {
        if (!getAuthToken()) {
          this.showLoginModal();
          return;
        }
        try {
          const me = await api.me();
          this.setLoggedInUser(me.user);
        } catch {
          this.showLoginModal();
          return;
        }
      }
    } catch {
      // ignore if status check fails
    }
    await this.refreshDevices();
    this.alarms.connectDebugStream();
  }

  setLoggedInUser(user) {
    const badge = document.getElementById("authUserBadge");
    const btnOut = document.getElementById("btnLogout");
    if (user && user.username) {
      badge.textContent = `${user.username} (${user.role})`;
      badge.classList.remove("hidden");
      btnOut.classList.remove("hidden");
    } else {
      badge.classList.add("hidden");
      btnOut.classList.add("hidden");
    }
  }

  showLoginModal() {
    document.getElementById("loginErrorMsg").textContent = "";
    document.getElementById("loginModal").classList.remove("hidden");
  }

  _bindAuth() {
    window.addEventListener("vpt-auth-required", () => this.showLoginModal());

    document.getElementById("loginForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const user = document.getElementById("loginUser").value.trim();
      const pass = document.getElementById("loginPass").value;
      const errEl = document.getElementById("loginErrorMsg");
      errEl.textContent = "";
      try {
        const rsp = await api.login(user, pass);
        setAuthToken(rsp.token);
        this.setLoggedInUser(rsp.user);
        document.getElementById("loginModal").classList.add("hidden");
        await this.refreshDevices();
        this.alarms.connectDebugStream();
        this.toast(`Signed in as ${rsp.user.username}`);
      } catch (err) {
        errEl.textContent = err.message;
      }
    });

    document.getElementById("authUserBadge").style.cursor = "pointer";
    document.getElementById("authUserBadge").title = "Open My Profile & Users";
    document.getElementById("authUserBadge").addEventListener("click", () => this.switchTab("users"));

    document.getElementById("btnLogout").addEventListener("click", async () => {
      try {
        await api.logout();
      } catch {}
      setAuthToken("");
      this.setLoggedInUser(null);
      this.live.stopAll();
      this.showLoginModal();
    });
  }

  getActiveDevice() {
    return this.devices.find((d) => d.id === this.activeDeviceId) || null;
  }

  setActiveDevice(id) {
    this.activeDeviceId = id;
    const dev = this.getActiveDevice();
    document.getElementById("activeDeviceLabel").textContent = dev
      ? `${dev.name} (${dev.host}:${dev.port})`
      : "—";
    this.playback.syncDeviceList(this.devices, this.activeDeviceId);
    this.config.syncDeviceList(this.devices, this.activeDeviceId);
    this.renderDevices();
  }

  switchTab(tabName) {
    document.querySelectorAll("#mainTabs .tab").forEach((t) => {
      t.classList.toggle("active", t.dataset.tab === tabName);
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `tab-${tabName}`);
    });
    if (tabName === "playback") this.playback.drawTimeline();
    if (tabName === "users") this.users.loadAll();
    if (tabName === "alarms") {
      this.alarms.connectDebugStream();
      if (!this.alarms.alarmWs) {
        this.alarms.subscribeAllAlarms();
      }
    }
  }

  openEditDeviceModal(dev) {
    document.getElementById("deviceModalTitle").textContent = `Edit Camera — ${dev.name}`;
    document.getElementById("devId").value = dev.id;
    document.getElementById("devName").value = dev.name || "";
    document.getElementById("devHost").value = dev.host || "";
    document.getElementById("devPort").value = String(dev.port || 34567);
    document.getElementById("devHttpPort").value = String(dev.http_port || 80);
    document.getElementById("devUser").value = dev.username || "admin";
    const passEl = document.getElementById("devPass");
    passEl.value = "";
    passEl.placeholder = dev.has_password ? "(leave blank to keep saved password)" : "(optional)";
    document.getElementById("deviceModal").classList.remove("hidden");
  }

  _bindTopbar() {
    document.querySelectorAll("#mainTabs .tab").forEach((tab) => {
      tab.addEventListener("click", () => this.switchTab(tab.dataset.tab));
    });

    const langSelect = document.getElementById("langSelect");
    langSelect.addEventListener("change", () => this.applyLang(langSelect.value));

    const sidebar = document.getElementById("sidebarPanel");
    const toggleBtn = document.getElementById("btnToggleSidebar");
    if (sidebar && toggleBtn) {
      toggleBtn.addEventListener("click", () => sidebar.classList.toggle("sidebar-open"));
    }
  }

  closeMobileSidebar() {
    const sidebar = document.getElementById("sidebarPanel");
    if (sidebar && window.innerWidth <= 960) {
      sidebar.classList.remove("sidebar-open");
    }
  }

  applyLang(code) {
    const dict = I18N[code] || I18N.en;
    document.querySelectorAll("[data-i18n]").forEach((el) => {
      const key = el.getAttribute("data-i18n");
      if (dict[key]) el.textContent = dict[key];
    });
  }

  _bindModals() {
    const modal = document.getElementById("deviceModal");
    const form = document.getElementById("deviceForm");

    document.getElementById("btnAddDevice").addEventListener("click", () => {
      document.getElementById("deviceModalTitle").textContent = "Add Camera / DVR";
      document.getElementById("devId").value = "";
      form.reset();
      document.getElementById("devPort").value = "34567";
      document.getElementById("devHttpPort").value = "80";
      document.getElementById("devUser").value = "admin";
      document.getElementById("devPass").placeholder = "(optional)";
      modal.classList.remove("hidden");
    });

    document.getElementById("btnCancelDevice").addEventListener("click", () => {
      modal.classList.add("hidden");
    });

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const id = document.getElementById("devId").value;
      const rawPass = document.getElementById("devPass").value;
      const payload = {
        name: document.getElementById("devName").value.trim(),
        host: document.getElementById("devHost").value.trim(),
        port: Number(document.getElementById("devPort").value || 34567),
        http_port: Number(document.getElementById("devHttpPort").value || 80),
        username: document.getElementById("devUser").value.trim(),
      };
      // On edit, only overwrite password if the user typed a new one
      if (!id || rawPass !== "") {
        payload.password = rawPass;
      }
      try {
        let saved;
        if (id) {
          saved = await api.updateDevice(id, payload);
        } else {
          saved = await api.addDevice(payload);
        }
        modal.classList.add("hidden");
        await this.refreshDevices();
        this.setActiveDevice(saved.id);
        this.toast(`Saved "${saved.name}"`);
      } catch (err) {
        this.toast(`Save failed: ${err.message}`);
      }
    });

    // LAN Discovery Modal
    const scanModal = document.getElementById("scanModal");
    document.getElementById("btnCloseScan").addEventListener("click", () => {
      scanModal.classList.add("hidden");
    });
    document.getElementById("btnScanLan").addEventListener("click", async () => {
      scanModal.classList.remove("hidden");
      const out = document.getElementById("scanResults");
      out.innerHTML = `<div class="empty-hint">Broadcasting UDP discovery on port 34569...</div>`;
      try {
        const rsp = await api.discoverLan(2.5);
        const list = rsp.devices || [];
        if (!list.length) {
          out.innerHTML = `<div class="empty-hint">No Xiongmai/DVRIP cameras responded on UDP 34569. You can still add a camera manually by IP.</div>`;
          return;
        }
        out.innerHTML = "";
        for (const d of list) {
          const row = document.createElement("div");
          row.className = "file-item";
          row.innerHTML = `
            <div><strong>${d.host_name || d.host}</strong> — <code>${d.host}:${d.tcp_port}</code></div>
            <div class="mini-label">MAC: ${d.mac || "—"} | HTTP: ${d.http_port} | SN: ${d.serial || "—"}</div>
            <div class="file-item-actions">
              <button class="btn btn-sm btn-primary btn-import">+ Add Device</button>
            </div>
          `;
          row.querySelector(".btn-import").addEventListener("click", async () => {
            const added = await api.addDevice({
              name: d.host_name || `Camera ${d.host}`,
              host: d.host,
              port: d.tcp_port || 34567,
              http_port: d.http_port || 80,
              username: "admin",
              password: "",
              mac: d.mac || "",
              serial: d.serial || "",
            });
            scanModal.classList.add("hidden");
            await this.refreshDevices();
            this.setActiveDevice(added.id);
            this.toast(`Added ${added.host}`);
          });
          out.appendChild(row);
        }
      } catch (err) {
        out.innerHTML = `<div class="empty-hint">Scan error: ${err.message}</div>`;
      }
    });
  }

  async refreshHealth() {
    const badge = document.getElementById("healthBadge");
    try {
      const h = await api.health();
      const ffOk = h.ffmpeg && h.ffmpeg !== "missing";
      badge.textContent = `Bridge :${h.bridge_port} | FFmpeg ${ffOk ? "OK" : "Missing"}`;
      badge.classList.toggle("ok", ffOk);
    } catch {
      badge.textContent = "Backend offline";
    }
  }

  async refreshDevices() {
    try {
      this.devices = await api.listDevices();
      if (!this.activeDeviceId && this.devices.length > 0) {
        this.activeDeviceId = this.devices[0].id;
      }
      const active = this.getActiveDevice();
      document.getElementById("activeDeviceLabel").textContent = active
        ? `${active.name} (${active.host}:${active.port})`
        : "—";
      this.playback.syncDeviceList(this.devices, this.activeDeviceId);
      this.config.syncDeviceList(this.devices, this.activeDeviceId);
      this.renderDevices();
    } catch (err) {
      this.toast(`Failed to load devices: ${err.message}`);
    }
  }

  renderDevices() {
    const list = document.getElementById("deviceList");
    if (!this.devices.length) {
      list.innerHTML = `<div class="empty-hint">No cameras added yet. Click "+ Add" or "Scan LAN".</div>`;
      return;
    }
    list.innerHTML = "";
    for (const dev of this.devices) {
      const card = document.createElement("div");
      card.className = `device-card${dev.id === this.activeDeviceId ? " active" : ""}`;
      card.innerHTML = `
        <div class="device-card-head">
          <span class="device-title">${dev.name}</span>
          <span class="status-pill ${dev.connected ? "ok" : ""}">${dev.connected ? "Online" : "Offline"}</span>
        </div>
        <div class="device-meta">${dev.host}:${dev.port} • ${dev.channels} CH</div>
        <div class="device-actions">
          <button class="btn btn-sm btn-primary btn-conn">${dev.connected ? "Reconnect" : "Connect"}</button>
          <button class="btn btn-sm btn-secondary btn-edit" title="Edit connection profile">Edit</button>
          <button class="btn btn-sm btn-secondary btn-cfg" title="Camera settings">⚙</button>
          <button class="btn btn-sm btn-secondary btn-del" title="Remove">✕</button>
        </div>
        <div class="ch-pills"></div>
      `;
      card.addEventListener("click", () => this.setActiveDevice(dev.id));

      card.querySelector(".btn-conn").addEventListener("click", async (e) => {
        e.stopPropagation();
        this.toast(`Connecting to ${dev.host}:${dev.port}...`);
        try {
          const rsp = await api.connectDevice(dev.id);
          this.toast(`Connected "${dev.name}" (${rsp.channels} CH)`);
          await this.refreshDevices();
          this.setActiveDevice(dev.id);
          // Open in the next sequential tile (auto-expanding grid 1x1 -> 2x2 -> 3x3 -> 4x4 as needed)
          this.live.openChannelSequential(dev.id, 0);
          this.closeMobileSidebar();
        } catch (err) {
          this.toast(`Connect failed: ${err.message}`);
        }
      });

      card.querySelector(".btn-edit").addEventListener("click", (e) => {
        e.stopPropagation();
        this.openEditDeviceModal(dev);
      });

      card.querySelector(".btn-cfg").addEventListener("click", async (e) => {
        e.stopPropagation();
        this.setActiveDevice(dev.id);
        this.switchTab("config");
        await this.config.loadAllSettings();
      });

      card.querySelector(".btn-del").addEventListener("click", async (e) => {
        e.stopPropagation();
        if (!confirm(`Remove "${dev.name}"?`)) return;
        await api.deleteDevice(dev.id);
        if (this.activeDeviceId === dev.id) this.activeDeviceId = null;
        await this.refreshDevices();
      });

      const pills = card.querySelector(".ch-pills");
      const chCount = Math.min(dev.channels || 1, 32);
      for (let ch = 0; ch < chCount; ch++) {
        const pill = document.createElement("button");
        pill.className = "ch-pill";
        pill.textContent = chCount === 1 ? "▶ Open Live" : `CH ${ch + 1}`;
        pill.addEventListener("click", (e) => {
          e.stopPropagation();
          this.setActiveDevice(dev.id);
          this.live.openChannelSequential(dev.id, ch);
          this.closeMobileSidebar();
        });
        pills.appendChild(pill);
      }
      list.appendChild(card);
    }
  }

  toast(message) {
    const el = document.getElementById("toast");
    el.textContent = message;
    el.classList.remove("hidden");
    clearTimeout(this.toastTimer);
    this.toastTimer = setTimeout(() => el.classList.add("hidden"), 3800);
  }
}

window.addEventListener("DOMContentLoaded", () => {
  window.__app = new VideoPlayToolApp();
});
