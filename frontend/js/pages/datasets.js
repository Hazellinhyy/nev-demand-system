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

function formatSize(bytes) {
  const n = Number(bytes || 0);
  if (!n) return "内存/SQLite";
  if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(2)} MB`;
  return `${(n / 1024).toFixed(1)} KB`;
}

export async function loadDatasets() {
  if (!hasRole("admin", "analyst") || !$("datasetsTable")) return;
  const currentUser = getCurrentUser();
  const data = await request("/api/datasets");
  const isAdmin = currentUser?.role === "admin";

  if ($("systemAssetsTable") && Array.isArray(data.system_assets)) {
    $("systemAssetsTable").innerHTML = data.system_assets
      .map(
        (a) => `
        <tr>
          <td><b>${esc(a.name)}</b></td>
          <td>${renderStatusBadge(a.source_type)}</td>
          <td><code>${esc(a.file_type)}</code></td>
          <td><code>${esc(a.version)}</code></td>
          <td>${esc(a.time_range)}</td>
          <td>${fmt(a.row_count)}</td>
          <td>${formatSize(a.size_bytes)}</td>
          <td><code>${esc(String(a.sha256 || "").slice(0, 14))}…</code></td>
          <td>${renderStatusBadge(a.status)}</td>
          <td><small>${esc(a.usage_scope)}</small></td>
        </tr>
      `,
      )
      .join("");
  }

  if (!data.items.length) {
    $("datasetsTable").innerHTML =
      '<tr><td colspan="11" style="text-align:center;color:var(--text-muted)">尚无上传归档的数据集，可选择本地 CSV / XLSX 文件上传登记</td></tr>';
    return;
  }

  $("datasetsTable").innerHTML = data.items
    .map((d) => {
      const shaShort = d.sha256 ? `${String(d.sha256).slice(0, 12)}…` : "-";
      const adminOps = isAdmin
        ? `
          <button class="tiny-action" data-approve-ds="${d.id}">通过</button>
          <button class="tiny-action" data-reject-ds="${d.id}">驳回</button>
          <button class="tiny-danger" data-del-ds="${d.id}">删除</button>
        `
        : "";
      return `
        <tr>
          <td>#${d.id}</td>
          <td><b>${esc(d.original_name)}</b></td>
          <td>${renderStatusBadge(d.source_type || "上传归档")}</td>
          <td><code>${esc(d.file_type)}</code></td>
          <td><code>${esc(d.version || `archive-v${d.id}`)}</code></td>
          <td>${fmt(d.row_count)}</td>
          <td>${formatSize(d.size_bytes)}</td>
          <td><code>${esc(shaShort)}</code></td>
          <td>${esc(d.uploader || d.username)}</td>
          <td>${renderStatusBadge(d.status)}</td>
          <td>${esc(d.uploaded_at)}</td>
          <td>
            <button class="tiny-action" data-detail-ds="${d.id}">详情/质量报告</button>
            ${adminOps}
          </td>
        </tr>
      `;
    })
    .join("");
}

export async function showDatasetDetail(datasetId) {
  const box = $("datasetDetailPanel");
  const body = $("datasetDetailBody");
  if (!box || !body) return;
  box.classList.remove("hidden");
  body.innerHTML = '<div class="message">正在读取数据集结构、编码与客观质量报告…</div>';
  try {
    const d = await request(`/api/datasets/${datasetId}`);
    const qr = d.quality_report || {};
    const colsHtml = (d.columns || []).length
      ? d.columns.map((c) => `<span class="tag">${esc(c)}</span>`).join(" ")
      : '<span style="color:var(--text-muted)">无列信息</span>';
    const matchedFields = (qr.matched_standard_fields || []).join("、") || "无";
    const missingFields = (qr.missing_standard_fields || []).join("、") || "无（已齐备）";

    body.innerHTML = `
      <div class="quality-grid" style="margin-bottom: 12px">
        <div class="quality-item"><small>数据集名称与版本</small><b>${esc(d.original_name)} (${esc(d.version)})</b></div>
        <div class="quality-item"><small>来源分类与编码</small><b>${esc(d.source_type)} · ${esc(d.encoding)}</b></div>
        <div class="quality-item"><small>样本行数与时间范围</small><b>${fmt(d.row_count)} 行 · ${esc(d.time_range)}</b></div>
        <div class="quality-item"><small>非空完整率</small><b>${qr.non_null_rate ?? 100}%（缺失 ${fmt(qr.missing_cells)} 格）</b></div>
        <div class="quality-item"><small>完全重复行数</small><b>${fmt(qr.duplicate_rows)} 行</b></div>
        <div class="quality-item"><small>审核状态与审核人</small><b>${esc(d.status)}${d.reviewed_by ? `（${esc(d.reviewed_by)}）` : ""}</b></div>
      </div>
      <div class="message" style="margin-bottom: 10px">
        <div><b>SHA256 摘要：</b><code>${esc(d.sha256)}</code></div>
        <div style="margin-top: 4px"><b>标准字段映射检查：</b>已识别 [${esc(matchedFields)}]；缺失 [${esc(missingFields)}]</div>
        <div style="margin-top: 4px"><b>正式数据源切换审批状态：</b>${esc(qr.switch_approval_status)}</div>
        <div style="margin-top: 4px"><b>资产隔离说明：</b>${esc(d.usage_scope)}</div>
      </div>
      <div>
        <small style="color:var(--text-muted);display:block;margin-bottom:6px">字段结构清单（共 ${fmt(qr.column_count ?? (d.columns || []).length)} 列）：</small>
        <div style="display:flex;flex-wrap:wrap;gap:6px">${colsHtml}</div>
      </div>
    `;
  } catch (err) {
    body.innerHTML = `<div class="message error">${esc(err.message)}</div>`;
  }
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
    msg.textContent = "正在上传并校验数据集行数、编码、SHA256 摘要与列名…";
  }
  try {
    const r = await request("/api/datasets/upload", {
      method: "POST",
      body: form,
    });
    if (msg) {
      msg.className = "message success";
      msg.textContent =
        `上传成功：${r.original_name}（版本 ${r.version || "-"}，共 ${fmt(r.row_count)} 行，` +
        `SHA256: ${String(r.sha256 || "").slice(0, 12)}…），当前状态为“${r.status}”（仅归档登记，不自动进入训练集）。`;
    }
    showToast(`数据集 ${r.original_name} 上传登记成功`, "success");
    input.value = "";
    await loadDatasets();
    if (r.id) {
      await showDatasetDetail(r.id);
    }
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
  $("closeDatasetDetailBtn")?.addEventListener("click", () => {
    $("datasetDetailPanel")?.classList.add("hidden");
  });

  $("datasetsTable")?.addEventListener("click", async (e) => {
    const detailId = e.target.getAttribute("data-detail-ds");
    const approveId = e.target.getAttribute("data-approve-ds");
    const rejectId = e.target.getAttribute("data-reject-ds");
    const delId = e.target.getAttribute("data-del-ds");
    if (detailId) {
      await showDatasetDetail(detailId);
    } else if (approveId || rejectId) {
      const id = approveId || rejectId;
      await request(`/api/admin/datasets/${id}/review`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ decision: approveId ? "approve" : "reject" }),
      });
      await loadDatasets();
      await showDatasetDetail(id);
    } else if (delId) {
      await request(`/api/datasets/${delId}`, { method: "DELETE" });
      $("datasetDetailPanel")?.classList.add("hidden");
      await loadDatasets();
    }
  });
}
