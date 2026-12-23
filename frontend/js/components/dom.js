export const $ = (id) => document.getElementById(id);

export const fmt = (n) => Number(n || 0).toLocaleString("zh-CN");

export function esc(value) {
  return String(value ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;",
      })[c],
  );
}

export function showToast(text, type = "info") {
  const box = $("toastContainer");
  if (!box || !text) return;
  const item = document.createElement("div");
  item.className = `toast-item ${type}`;
  item.textContent = text;
  box.appendChild(item);
  setTimeout(() => {
    item.remove();
  }, 3400);
}

export function statusBadgeClass(stateText) {
  const s = String(stateText || "");
  if (
    s.includes("已入库") ||
    s.includes("已完成") ||
    s.includes("已审核通过") ||
    s.includes("已发布") ||
    s === "published" ||
    s.includes("启用")
  ) {
    return "success";
  }
  if (
    s.includes("待") ||
    s.includes("运行中") ||
    s.includes("部分") ||
    s.includes("对照") ||
    s.includes("已停止") ||
    s.includes("中断")
  ) {
    return "warning";
  }
  if (
    s.includes("失败") ||
    s.includes("异常") ||
    s.includes("未通过") ||
    s.includes("禁用")
  ) {
    return "danger";
  }
  return "info";
}

export function renderStatusBadge(text) {
  const label = String(text ?? "-");
  return `<span class="status-badge ${statusBadgeClass(label)}">${esc(label)}</span>`;
}

export function renderBasisRows(tableId, countId, rows) {
  const list = rows || [];
  if ($(countId)) $(countId).textContent = fmt(list.length);
  if (!$(tableId)) return;
  if (!list.length) {
    $(tableId).innerHTML =
      '<tr><td colspan="6" style="text-align:center;color:var(--text-muted)">暂无销量与能源依据明细</td></tr>';
    return;
  }
  $(tableId).innerHTML = list
    .map(
      (r) => `
      <tr>
        <td>${esc(r.year_month ?? r["月份"])}</td>
        <td>${esc(r.rank ?? r["排名"])}</td>
        <td>${esc(r.maker ?? r["厂商"])}</td>
        <td><b>${fmt(r.sales ?? r["销量"])}</b></td>
        <td>${renderStatusBadge(r.energy_type ?? r["能源类别"])}</td>
        <td>${esc(r.energy_Rule || r.energy_evidence || r["依据及生效月"])}</td>
      </tr>
    `,
    )
    .join("");
}
