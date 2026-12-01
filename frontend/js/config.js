/**
 * Device Configuration controller:
 *  - Visual Camera Settings forms (Image/Orientation, Video/Audio Encoding, Motion Detection, General)
 *  - System/Storage/Users overview
 *  - Open Raw JSON section inspector/editor
 */

import { api } from "./api.js";

const isHexTrue = (v) => v === true || v === 1 || v === "1" || v === "0x00000001";
const toHexBool = (b) => (b ? "0x00000001" : "0x00000000");

export class ConfigController {
  constructor(app) {
    this.app = app;
    this.sectionSelect = document.getElementById("cfgSectionSelect");
    this.customInput = document.getElementById("cfgSectionCustom");
    this.editor = document.getElementById("cfgJsonEditor");
    this.statusEl = document.getElementById("cfgStatusMsg");
    this.devSelect = document.getElementById("cfgDeviceSelect");

    // Preserve fetched full payloads so partial visual edits never drop firmware-specific keys
    this._cache = {
      deviceId: null,
      camera: null,
      encode: null,
      motion: null,
      general: null,
    };

    document.getElementById("btnCfgRefresh").addEventListener("click", () => this.loadAllSettings());
    document.getElementById("btnCfgSaveAll").addEventListener("click", () => this.saveAllSettings());
    document.getElementById("btnCfgReboot").addEventListener("click", () => this.reboot());
    document.getElementById("btnCfgGetSection").addEventListener("click", () => this.getSection());
    document.getElementById("btnCfgSetSection").addEventListener("click", () => this.saveSection());

    document.getElementById("btnSaveImage").addEventListener("click", () => this.saveImageSettings());
    document.getElementById("btnSaveEncode").addEventListener("click", () => this.saveEncodeSettings());
    document.getElementById("btnSaveMotion").addEventListener("click", () => this.saveMotionSettings());
    document.getElementById("btnSaveGeneral").addEventListener("click", () => this.saveGeneralSettings());

    this.devSelect.addEventListener("change", () => {
      const id = this.devSelect.value;
      if (id) {
        this.app.setActiveDevice(id);
        this.loadAllSettings();
      }
    });
    this._loadSectionList();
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

  _channelIndex() {
    return 0;
  }

  async _loadSectionList() {
    try {
      const rsp = await api.listConfigSections();
      this.sectionSelect.innerHTML = "";
      for (const name of rsp.sections || []) {
        const opt = document.createElement("option");
        opt.value = name;
        opt.textContent = name;
        this.sectionSelect.appendChild(opt);
      }
    } catch {
      // ignore on init
    }
  }

  async loadAllSettings() {
    const dev = this.app.getActiveDevice();
    if (!dev) {
      this.app.toast("Select a camera/DVR first.");
      return;
    }
    const sysOut = document.getElementById("cfgSystemOut");
    const usersOut = document.getElementById("cfgUsersOut");
    sysOut.textContent = "Querying camera settings...";
    usersOut.textContent = "Querying users...";

    const results = await Promise.allSettled([
      api.getSystemOverview(dev.id),
      api.getUsers(dev.id),
      api.getConfigSection(dev.id, "Camera.Param"),
      api.getConfigSection(dev.id, "Simplify.Encode"),
      api.getConfigSection(dev.id, "Detect.MotionDetect"),
      api.getConfigSection(dev.id, "General.General"),
    ]);

    this._cache.deviceId = dev.id;
    sysOut.textContent =
      results[0].status === "fulfilled"
        ? JSON.stringify(results[0].value, null, 2)
        : `Error: ${results[0].reason?.message}`;
    usersOut.textContent =
      results[1].status === "fulfilled"
        ? JSON.stringify(results[1].value, null, 2)
        : `Error: ${results[1].reason?.message}`;

    this._cache.camera = results[2].status === "fulfilled" ? results[2].value.value : null;
    this._cache.encode = results[3].status === "fulfilled" ? results[3].value.value : null;
    this._cache.motion = results[4].status === "fulfilled" ? results[4].value.value : null;
    this._cache.general = results[5].status === "fulfilled" ? results[5].value.value : null;

    this._populateVisualForms();
    this.app.toast(`Settings loaded for "${dev.name}".`);
  }

  _populateVisualForms() {
    const ch = this._channelIndex();

    // 1. Camera.Param
    const camArr = Array.isArray(this._cache.camera) ? this._cache.camera : this._cache.camera ? [this._cache.camera] : [];
    const cam = camArr[ch] || camArr[0];
    if (cam) {
      document.getElementById("cfgPicFlip").checked = isHexTrue(cam.PictureFlip);
      document.getElementById("cfgPicMirror").checked = isHexTrue(cam.PictureMirror);
      document.getElementById("cfgBlcMode").checked = isHexTrue(cam.BLCMode);
      document.getElementById("cfgRejectFlicker").checked = isHexTrue(cam.RejectFlicker);
      if (cam.DayNightColor !== undefined) document.getElementById("cfgDayNight").value = String(cam.DayNightColor);
      if (cam.ElecLevel !== undefined) document.getElementById("cfgElecLevel").value = String(cam.ElecLevel);
    }

    // 2. Simplify.Encode
    const encArr = Array.isArray(this._cache.encode) ? this._cache.encode : this._cache.encode ? [this._cache.encode] : [];
    const enc = encArr[ch] || encArr[0];
    if (enc) {
      const main = enc.MainFormat || {};
      const mv = main.Video || {};
      const sub = enc.ExtraFormat || {};
      const sv = sub.Video || {};
      if (mv.Compression) document.getElementById("cfgMainCodec").value = mv.Compression;
      if (mv.Resolution) document.getElementById("cfgMainRes").value = mv.Resolution;
      if (mv.FPS !== undefined) document.getElementById("cfgMainFps").value = String(mv.FPS);
      if (mv.BitRate !== undefined) document.getElementById("cfgMainBitrate").value = String(mv.BitRate);
      document.getElementById("cfgMainAudio").checked = Boolean(main.AudioEnable);

      if (sv.Compression) document.getElementById("cfgSubCodec").value = sv.Compression;
      if (sv.FPS !== undefined) document.getElementById("cfgSubFps").value = String(sv.FPS);
      document.getElementById("cfgSubAudio").checked = Boolean(sub.AudioEnable);
    }

    // 3. Detect.MotionDetect
    const motArr = Array.isArray(this._cache.motion) ? this._cache.motion : this._cache.motion ? [this._cache.motion] : [];
    const mot = motArr[ch] || motArr[0];
    if (mot) {
      document.getElementById("cfgMotionEnable").checked = Boolean(mot.Enable);
      if (mot.Level !== undefined) document.getElementById("cfgMotionLevel").value = String(mot.Level);
      const eh = mot.EventHandler || {};
      document.getElementById("cfgMotionRecord").checked = Boolean(eh.RecordEnable);
      document.getElementById("cfgMotionSnap").checked = Boolean(eh.SnapEnable);
      document.getElementById("cfgMotionBeep").checked = Boolean(eh.BeepEnable);
      document.getElementById("cfgMotionMessage").checked = Boolean(eh.MessageEnable);
    }

    // 4. General.General
    const gen = this._cache.general;
    if (gen && typeof gen === "object") {
      if (gen.MachineName !== undefined) document.getElementById("cfgMachineName").value = String(gen.MachineName);
      if (gen.OverWrite !== undefined) document.getElementById("cfgOverWrite").value = String(gen.OverWrite);
      if (gen.AutoLogout !== undefined) document.getElementById("cfgAutoLogout").value = String(gen.AutoLogout);
      if (gen.VideoOutPut !== undefined) document.getElementById("cfgVideoOut").value = String(gen.VideoOutPut);
    }
  }

  async _ensureLoaded(sectionKey, sectionName) {
    const dev = this.app.getActiveDevice();
    if (!dev) throw new Error("Select a camera/DVR first.");
    if (this._cache.deviceId !== dev.id || !this._cache[sectionKey]) {
      const rsp = await api.getConfigSection(dev.id, sectionName);
      this._cache.deviceId = dev.id;
      this._cache[sectionKey] = rsp.value;
    }
    return dev;
  }

  async saveImageSettings() {
    try {
      const dev = await this._ensureLoaded("camera", "Camera.Param");
      const ch = this._channelIndex();
      const isArr = Array.isArray(this._cache.camera);
      const payload = structuredClone(this._cache.camera);
      const target = isArr ? payload[ch] || payload[0] : payload;
      target.PictureFlip = toHexBool(document.getElementById("cfgPicFlip").checked);
      target.PictureMirror = toHexBool(document.getElementById("cfgPicMirror").checked);
      target.BLCMode = toHexBool(document.getElementById("cfgBlcMode").checked);
      target.RejectFlicker = toHexBool(document.getElementById("cfgRejectFlicker").checked);
      target.DayNightColor = document.getElementById("cfgDayNight").value;
      target.ElecLevel = Number(document.getElementById("cfgElecLevel").value || 50);

      const rsp = await api.setConfigSection(dev.id, "Camera.Param", payload);
      this._cache.camera = payload;
      this.app.toast(`Image settings saved (Ret=${rsp.ret})`);
    } catch (err) {
      this.app.toast(`Save Image failed: ${err.message}`);
    }
  }

  async saveEncodeSettings() {
    try {
      const dev = await this._ensureLoaded("encode", "Simplify.Encode");
      const ch = this._channelIndex();
      const isArr = Array.isArray(this._cache.encode);
      const payload = structuredClone(this._cache.encode);
      const target = isArr ? payload[ch] || payload[0] : payload;

      target.MainFormat = target.MainFormat || { Video: {} };
      target.MainFormat.Video = target.MainFormat.Video || {};
      target.MainFormat.Video.Compression = document.getElementById("cfgMainCodec").value;
      const resVal = document.getElementById("cfgMainRes").value.trim();
      if (resVal) target.MainFormat.Video.Resolution = resVal;
      target.MainFormat.Video.FPS = Number(document.getElementById("cfgMainFps").value || 15);
      target.MainFormat.Video.BitRate = Number(document.getElementById("cfgMainBitrate").value || 1536);
      target.MainFormat.AudioEnable = document.getElementById("cfgMainAudio").checked;

      target.ExtraFormat = target.ExtraFormat || { Video: {} };
      target.ExtraFormat.Video = target.ExtraFormat.Video || {};
      target.ExtraFormat.Video.Compression = document.getElementById("cfgSubCodec").value;
      target.ExtraFormat.Video.FPS = Number(document.getElementById("cfgSubFps").value || 12);
      target.ExtraFormat.AudioEnable = document.getElementById("cfgSubAudio").checked;

      const rsp = await api.setConfigSection(dev.id, "Simplify.Encode", payload);
      this._cache.encode = payload;
      this.app.toast(`Encoding settings saved (Ret=${rsp.ret}${rsp.reboot_required ? ", reboot required" : ""})`);
    } catch (err) {
      this.app.toast(`Save Encoding failed: ${err.message}`);
    }
  }

  async saveMotionSettings() {
    try {
      const dev = await this._ensureLoaded("motion", "Detect.MotionDetect");
      const ch = this._channelIndex();
      const isArr = Array.isArray(this._cache.motion);
      const payload = structuredClone(this._cache.motion);
      const target = isArr ? payload[ch] || payload[0] : payload;

      target.Enable = document.getElementById("cfgMotionEnable").checked;
      target.Level = Number(document.getElementById("cfgMotionLevel").value || 3);
      target.EventHandler = target.EventHandler || {};
      target.EventHandler.RecordEnable = document.getElementById("cfgMotionRecord").checked;
      target.EventHandler.SnapEnable = document.getElementById("cfgMotionSnap").checked;
      target.EventHandler.BeepEnable = document.getElementById("cfgMotionBeep").checked;
      target.EventHandler.MessageEnable = document.getElementById("cfgMotionMessage").checked;

      const rsp = await api.setConfigSection(dev.id, "Detect.MotionDetect", payload);
      this._cache.motion = payload;
      this.app.toast(`Motion settings saved (Ret=${rsp.ret})`);
    } catch (err) {
      this.app.toast(`Save Motion failed: ${err.message}`);
    }
  }

  async saveGeneralSettings() {
    try {
      const dev = await this._ensureLoaded("general", "General.General");
      const payload = structuredClone(this._cache.general);
      payload.MachineName = document.getElementById("cfgMachineName").value.trim() || payload.MachineName;
      payload.OverWrite = document.getElementById("cfgOverWrite").value;
      payload.AutoLogout = Number(document.getElementById("cfgAutoLogout").value || 0);
      payload.VideoOutPut = document.getElementById("cfgVideoOut").value;

      const rsp = await api.setConfigSection(dev.id, "General.General", payload);
      this._cache.general = payload;
      this.app.toast(`General settings saved (Ret=${rsp.ret})`);
    } catch (err) {
      this.app.toast(`Save General failed: ${err.message}`);
    }
  }

  async saveAllSettings() {
    await this.saveImageSettings();
    await this.saveEncodeSettings();
    await this.saveMotionSettings();
    await this.saveGeneralSettings();
  }

  _activeSectionName() {
    const custom = this.customInput.value.trim();
    return custom || this.sectionSelect.value;
  }

  async getSection() {
    const dev = this.app.getActiveDevice();
    if (!dev) {
      this.app.toast("Select a camera/DVR first.");
      return;
    }
    const section = this._activeSectionName();
    this.statusEl.textContent = `Loading ${section}...`;
    try {
      const rsp = await api.getConfigSection(dev.id, section);
      this.editor.value = JSON.stringify(rsp.value, null, 2);
      this.statusEl.textContent = `Loaded "${section}" (Ret=${rsp.ret})`;
    } catch (err) {
      this.statusEl.textContent = `GET failed: ${err.message}`;
      this.app.toast(`GET ${section} failed: ${err.message}`);
    }
  }

  async saveSection() {
    const dev = this.app.getActiveDevice();
    if (!dev) {
      this.app.toast("Select a camera/DVR first.");
      return;
    }
    const section = this._activeSectionName();
    let parsed;
    try {
      parsed = JSON.parse(this.editor.value);
    } catch (err) {
      this.statusEl.textContent = `Invalid JSON: ${err.message}`;
      return;
    }
    try {
      const rsp = await api.setConfigSection(dev.id, section, parsed);
      this.statusEl.textContent = `Saved "${section}" (Ret=${rsp.ret}${rsp.reboot_required ? ", reboot required" : ""})`;
      this.app.toast(`Configuration "${section}" saved.`);
    } catch (err) {
      this.statusEl.textContent = `PUT failed: ${err.message}`;
      this.app.toast(`Save failed: ${err.message}`);
    }
  }

  async reboot() {
    const dev = this.app.getActiveDevice();
    if (!dev) {
      this.app.toast("Select a camera/DVR first.");
      return;
    }
    if (!confirm(`Reboot device "${dev.name}" (${dev.host})?`)) return;
    try {
      await api.rebootDevice(dev.id);
      this.app.toast("Reboot command sent.");
    } catch (err) {
      this.app.toast(`Reboot failed: ${err.message}`);
    }
  }
}

