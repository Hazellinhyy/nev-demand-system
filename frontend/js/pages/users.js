import { $, esc, renderStatusBadge } from "../components/dom.js";
import { request } from "../api/client.js";
import { hasRole } from "../auth/session.js";

let usersInitialized = false;

export async function loadUsers() {
  if (!hasRole("admin") || !$("usersTable")) return;
  const data = await request("/api/admin/users");
  $("usersTable").innerHTML = data.items
    .map((u) => {
      const roleOptions = data.roles
        .map(
          (r) =>
            `<option value="${r}" ${u.role === r ? "selected" : ""}>${r}</option>`,
        )
        .join("");
      const toggleLabel = u.is_active ? "禁用账号" : "启用账号";
      const toggleClass = u.is_active ? "tiny-danger" : "tiny-action";
      return `
        <tr>
          <td>#${u.id}</td>
          <td>${esc(u.username)}</td>
          <td>
            <select data-role-select="${u.id}">
              ${roleOptions}
            </select>
          </td>
          <td>${renderStatusBadge(u.is_active ? "正常启用" : "已禁用")}</td>
          <td>${esc(u.created_at)}</td>
          <td>
            <button class="tiny-action" data-save-role="${u.id}">保存角色</button>
            <button class="${toggleClass}" data-toggle-user="${u.id}" data-active="${u.is_active ? "1" : "0"}">${toggleLabel}</button>
          </td>
        </tr>
      `;
    })
    .join("");
}

export function initUsersModule() {
  if (usersInitialized) return;
  usersInitialized = true;

  $("usersTable")?.addEventListener("click", async (e) => {
    const saveUid = e.target.getAttribute("data-save-role");
    const toggleUid = e.target.getAttribute("data-toggle-user");
    const msg = $("usersMessage");
    try {
      if (saveUid) {
        const select = document.querySelector(`[data-role-select="${saveUid}"]`);
        const updated = await request(`/api/admin/users/${saveUid}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ role: select.value }),
        });
        if (msg) {
          msg.className = "message success";
          msg.textContent = `已将用户 ${updated.username} 的角色更新为 ${updated.role}。`;
        }
        await loadUsers();
      } else if (toggleUid) {
        const isNowActive = e.target.getAttribute("data-active") === "1";
        const updated = await request(`/api/admin/users/${toggleUid}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ is_active: !isNowActive }),
        });
        if (msg) {
          msg.className = "message success";
          msg.textContent = `已${updated.is_active ? "启用" : "禁用"}账号 ${updated.username}。`;
        }
        await loadUsers();
      }
    } catch (err) {
      if (msg) {
        msg.className = "message error";
        msg.textContent = err.message;
      }
    }
  });
}
