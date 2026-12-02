/**
 * Users & My Profile controller:
 *  - Change My Data (update own username / password with current password verification)
 *  - Admin User Management (create, change role, activate/disable, reset password, delete)
 *  - Security Audit Log viewer
 */

import { api, setAuthToken } from "./api.js";

export class UsersController {
  constructor(app) {
    this.app = app;
    this.usersListEl = document.getElementById("usersList");
    this.auditEl = document.getElementById("auditLogFeed");
    this.profileMsgEl = document.getElementById("myProfileMsg");

    document.getElementById("btnUsersRefresh").addEventListener("click", () => this.loadAll());
    document.getElementById("myProfileForm").addEventListener("submit", (e) => this._saveMyProfile(e));
    document.getElementById("createUserForm").addEventListener("submit", (e) => this._createUser(e));
  }

  async loadAll() {
    await this.loadMyProfile();
    await Promise.allSettled([this.loadUsers(), this.loadAuditLogs()]);
  }

  async loadMyProfile() {
    try {
      const rsp = await api.me();
      const user = rsp.user || {};
      document.getElementById("myUsername").value = user.username || "";
      document.getElementById("myRole").value = user.role || "admin";
    } catch (err) {
      this.profileMsgEl.textContent = `Could not load profile: ${err.message}`;
    }
  }

  async _saveMyProfile(e) {
    e.preventDefault();
    const newUsername = document.getElementById("myUsername").value.trim();
    const currentPassword = document.getElementById("myCurrentPass").value;
    const newPassword = document.getElementById("myNewPass").value;

    const payload = { current_password: currentPassword, new_username: newUsername };
    if (newPassword) payload.new_password = newPassword;

    this.profileMsgEl.textContent = "Saving...";
    try {
      const rsp = await api.updateMe(payload);
      if (rsp.token) setAuthToken(rsp.token);
      if (rsp.user) this.app.setLoggedInUser(rsp.user);
      document.getElementById("myCurrentPass").value = "";
      document.getElementById("myNewPass").value = "";
      this.profileMsgEl.textContent = `Profile updated (${rsp.user?.username}).`;
      this.app.toast("Your profile data has been updated.");
      await this.loadUsers();
    } catch (err) {
      this.profileMsgEl.textContent = `Error: ${err.message}`;
      this.app.toast(`Update failed: ${err.message}`);
    }
  }

  async _createUser(e) {
    e.preventDefault();
    const username = document.getElementById("newUserName").value.trim();
    const role = document.getElementById("newUserRole").value;
    const password = document.getElementById("newUserPass").value;
    try {
      await api.createUser({ username, role, password });
      document.getElementById("createUserForm").reset();
      this.app.toast(`User "${username}" created.`);
      await this.loadUsers();
      await this.loadAuditLogs();
    } catch (err) {
      this.app.toast(`Create user failed: ${err.message}`);
    }
  }

  async loadUsers() {
    try {
      const rsp = await api.listUsers();
      const users = rsp.users || [];
      if (!users.length) {
        this.usersListEl.innerHTML = `<div class="empty-hint">No users found.</div>`;
        return;
      }
      this.usersListEl.innerHTML = "";
      for (const u of users) {
        const row = document.createElement("div");
        row.className = "file-item";
        row.style.display = "flex";
        row.style.justifyContent = "space-between";
        row.style.alignItems = "center";
        row.style.gap = "10px";
        row.style.flexWrap = "wrap";

        row.innerHTML = `
          <div>
            <strong>${u.username}</strong>
            <span class="badge">${u.role}</span>
            <span class="status-pill ${u.is_active ? "ok" : ""}">${u.is_active ? "Active" : "Disabled"}</span>
            <span class="mini-label">Created: ${u.created_at || "—"}</span>
          </div>
          <div class="btn-row">
            <select class="select-sm role-sel">
              <option value="viewer" ${u.role === "viewer" ? "selected" : ""}>viewer</option>
              <option value="admin" ${u.role === "admin" ? "selected" : ""}>admin</option>
            </select>
            <button class="btn btn-sm btn-secondary btn-toggle">${u.is_active ? "Disable" : "Enable"}</button>
            <button class="btn btn-sm btn-secondary btn-reset">Reset Pass</button>
            <button class="btn btn-sm btn-danger btn-del">Delete</button>
          </div>
        `;

        row.querySelector(".role-sel").addEventListener("change", async (evt) => {
          try {
            await api.updateUser(u.username, { role: evt.target.value });
            this.app.toast(`Updated role for "${u.username}" to ${evt.target.value}`);
            await this.loadUsers();
          } catch (err) {
            this.app.toast(`Role update failed: ${err.message}`);
          }
        });

        row.querySelector(".btn-toggle").addEventListener("click", async () => {
          try {
            await api.updateUser(u.username, { is_active: !u.is_active });
            this.app.toast(`${u.username} ${u.is_active ? "disabled" : "enabled"}`);
            await this.loadUsers();
          } catch (err) {
            this.app.toast(`Toggle failed: ${err.message}`);
          }
        });

        row.querySelector(".btn-reset").addEventListener("click", async () => {
          const pw = prompt(`Enter new password for "${u.username}" (min 4 chars):`);
          if (!pw) return;
          try {
            await api.updateUser(u.username, { password: pw });
            this.app.toast(`Password reset for "${u.username}"`);
          } catch (err) {
            this.app.toast(`Reset failed: ${err.message}`);
          }
        });

        row.querySelector(".btn-del").addEventListener("click", async () => {
          if (!confirm(`Delete user "${u.username}"?`)) return;
          try {
            await api.deleteUser(u.username);
            this.app.toast(`Deleted "${u.username}"`);
            await this.loadUsers();
          } catch (err) {
            this.app.toast(`Delete failed: ${err.message}`);
          }
        });

        this.usersListEl.appendChild(row);
      }
    } catch (err) {
      this.usersListEl.innerHTML = `<div class="empty-hint">Admin access required to manage other users (${err.message}).</div>`;
    }
  }

  async loadAuditLogs() {
    try {
      const rsp = await api.getAuditLogs(100);
      const logs = rsp.logs || [];
      this.auditEl.innerHTML = "";
      if (!logs.length) {
        this.auditEl.innerHTML = `<div class="empty-hint">No audit events recorded yet.</div>`;
        return;
      }
      for (const item of logs) {
        const div = document.createElement("div");
        div.className = "log-row";
        div.innerHTML = `<span class="tag"></span><span class="body"></span>`;
        div.querySelector(".tag").textContent = `${item.created_at || ""} [${item.status_code}] ${item.username}@${item.client_ip}`;
        div.querySelector(".body").textContent = `${item.method} ${item.path}${item.detail ? " — " + item.detail : ""}`;
        this.auditEl.appendChild(div);
      }
    } catch (err) {
      this.auditEl.innerHTML = `<div class="empty-hint">Admin access required to view audit logs (${err.message}).</div>`;
    }
  }
}
