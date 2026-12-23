import {
  $,
  esc,
  fmt,
  renderStatusBadge,
  showToast,
} from "../components/dom.js";
import { request } from "../api/client.js";
import { getCurrentUser, hasRole, openAuthModal } from "../auth/session.js";

let datasetsInitialized = false;

export async function loadDatasets() {
  if (!hasRole("admin", "analyst") || !$("datasetsTable")) return;
  const currentUser = getCurrentUser();
  const data = await request("/api/datasets");
  const isAdmin = currentUser?.role === "admin";
  if (!data.items.length) {
    $("datasetsTable").innerHTML =
      '<tr><td colspan="9" style="text-align:center;color:var(--text-muted)">尚无上传归档的数据集，可选择本地 CSV / XLSX 文件上传</td></tr>';
    return;
  }
  $("datasetsTable").innerHTML = data.items
    .map((d) => {
      const kb = (Number(d.size_bytes || 0) / 1024).toFixed(1);
      const ops = isAdmin
        ? `
          <button class="tiny-action" data-approve-ds="${d.id}">通过</button>
          <button class="tiny-action" data-reject-ds="${d.id}">驳回</button>
          <button class="tiny-danger" data-del-ds="${d.id}">删除</button>
        `
        : '<span style="color:var(--text-muted)">等待管理员审核</span>';
      return `
        <tr>
          <td>#${d.id}</td>
          <td>${esc(d.original_name)}</td>
          <td>${esc(d.file_type)}</td>
          <td>${fmt(d.row_count)}</td>
          <td>${kb} KB</td>
          <td>${esc(d.uploader)}</td>
          <td>${renderStatusBadge(d.status)}</td>
          <td>${esc(d.uploaded_at)}</td>
          <td>${ops}</td>
        </tr>
      `;
    })
    .join("");
}

export async function uploadDataset() {
  if (!getCurrentUser()) {
    openAuthModal("login");
    return;
  }
  const input = $("datasetFile");
  const msg = $("datasetMessage");
  if (!input?.files || !input.files.length) {
    if (msg) {
      msg.className = "message error";
      msg.textContent = "请先选择要上传的 .csv 或 .xlsx 数据文件。";
    }
    return;
  }
  const form = new FormData();
  form.append("file", input.files[0]);
  if (msg) {
    msg.className = "message";
    msg.textContent = "正在上传并校验数据集行数与列名…";
  }
  try {
    const r = await request("/api/datasets/upload", {
      method: "POST",
      body: form,
    });
    if (msg) {
      msg.className = "message success";
      msg.textContent = `上传成功：${r.original_name}（共 ${fmt(r.row_count)} 行，列：${r.columns.join("、")}），当前状态为“${r.status}”。`;
    }
    showToast(`数据集 ${r.original_name} 上传成功`, "success");
    input.value = "";
    await loadDatasets();
  } catch (e) {
    if (msg) {
      msg.className = "message error";
      msg.textContent = e.message;
    }
  }
}

export function initDatasetsModule() {
  if (datasetsInitialized) return;
  datasetsInitialized = true;

  $("uploadDatasetBtn")?.addEventListener("click", uploadDataset);

  $("datasetsTable")?.addEventListener("click", async (e) => {
    const approveId = e.target.getAttribute("data-approve-ds");
    const rejectId = e.target.getAttribute("data-reject-ds");
    const delId = e.target.getAttribute("data-del-ds");
    if (approveId || rejectId) {
      const id = approveId || rejectId;
      await request(`/api/admin/datasets/${id}/review`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: approveId ? "approve" : "reject" }),
      });
      await loadDatasets();
    } else if (delId) {
      await request(`/api/datasets/${delId}`, { method: "DELETE" });
      await loadDatasets();
    }
  });
}
