import { $, esc, fmt } from "../components/dom.js";
import { request } from "../api/client.js";

let qualityInitialized = false;

export async function loadQuality() {
  const q = await request("/api/data-quality");
  const startMonth = q.sales_start || (q.month_range && q.month_range[0]) || "-";
  const endMonth = q.sales_end || (q.month_range && q.month_range[1]) || "-";
  const monthCount = q.sales_months ?? q.month_count ?? 0;
  const vehicles = q.sales_vehicles ?? q.unique_vehicles ?? 0;
  const makers = q.sales_makers ?? q.unique_makers ?? 0;
  const matchRate = q.energy_match_rate ?? q.energy_matched_ratio ?? 0;
  const multiRank = q.multi_rank_groups ?? q.duplicate_keys ?? 0;
  const completeness = q.completeness_rate ?? 100.0;
  const missingCells = q.missing_cells ?? 0;
  const unmatchedRows = q.energy_unmatched_rows ?? 0;
  const pendingRows = q.pending_verify_rows ?? 0;
  const conflictCount = q.identity_conflict_count ?? 0;
  const isolatedCount = q.isolated_snapshot_count ?? 0;
  const specPassRate = q.spec_validation_pass_rate ?? 100.0;

  const cells = [
    ["销量记录行数", fmt(q.sales_rows)],
    ["参数配置行数", fmt(q.spec_rows)],
    ["核心字段完整率", `${completeness}%（缺失 ${fmt(missingCells)} 格）`],
    ["时间跨度与覆盖", `${startMonth} ~ ${endMonth}（${fmt(monthCount)} 个月）`],
    ["独立车型 / 厂商", `${fmt(vehicles)} 款 / ${fmt(makers)} 家`],
    ["能源匹配率", `${matchRate}%（已匹配 ${fmt(q.energy_matched_rows)} 行）`],
    [
      "能源未匹配 / 待核验",
      `未匹配 ${fmt(unmatchedRows)} · 油电并存 ${fmt(pendingRows)}`,
    ],
    ["同月多排名组数", `${fmt(multiRank)} 组（不同编号分列）`],
    ["配置身份冲突隔离", `${fmt(conflictCount)} 款（快照隔离 ${fmt(isolatedCount)} 份）`],
    ["在售参数校验通过率", `${specPassRate}%`],
  ];

  if ($("qualityGrid")) {
    $("qualityGrid").innerHTML = cells
      .map(
        ([k, v]) => `<div class="quality-item"><small>${esc(k)}</small><b>${esc(v)}</b></div>`,
      )
      .join("");
  }

  if ($("qualityVersionDiff") && q.version_diff) {
    const vd = q.version_diff;
    const monthsText =
      vd.added_months && vd.added_months.length
        ? vd.added_months.join("、")
        : "无新增月份";
    $("qualityVersionDiff").innerHTML = `
      <tr>
        <td><b>清洗主表 (baseline)</b></td>
        <td>截至 ${esc(vd.baseline_cutoff)}</td>
        <td>${fmt(vd.baseline_rows)} 行</td>
        <td>0 行</td>
        <td>0 行（只读保护）</td>
        <td>—</td>
        <td>9,851 款主表配置</td>
        <td>5月修订 ${fmt(vd.may_2026_reconciled_cells)} 处 · 历史 ${fmt(vd.history_53_groups_reconciled)} 组 · 高值 ${fmt(vd.high_45_outliers_reconciled)} 条</td>
      </tr>
      <tr>
        <td><b>自动更新版 (extended)</b></td>
        <td>截至 ${esc(vd.extended_cutoff)}</td>
        <td>${fmt(vd.extended_rows)} 行</td>
        <td>+${fmt(vd.added_rows)} 行</td>
        <td>${fmt(vd.deleted_rows)} 行</td>
        <td>${esc(monthsText)}</td>
        <td>+${fmt(vd.approved_incremental_specs)} 款已入库（隔离 ${fmt(vd.isolated_incremental_specs)} 款）</td>
        <td>参数版本 <code>${esc(vd.spec_revision || "-")}</code> · 与基线物理隔离合并</td>
      </tr>
    `;
  }

  if ($("qualityProvenance") && q.provenance) {
    const p = q.provenance;
    $("qualityProvenance").innerHTML = `
      <div><small>当前激活版本</small><b>${esc(p.active_version)}（截至 ${esc(p.cutoff_month)}）</b></div>
      <div><small>主销量工作簿摘要</small><b>${esc(p.sales_source_file)} · <code>${esc(String(p.sales_source_sha256 || "").slice(0, 16))}…</code></b></div>
      <div><small>参数主表摘要</small><b>${esc(p.specs_source_file)} · <code>${esc(String(p.specs_source_sha256 || "").slice(0, 16))}…</code></b></div>
      <div><small>在售增量参数版本</small><b><code>${esc(p.spec_revision || "baseline")}</code></b></div>
    `;
  }

  if ($("qualityMetricDefs") && Array.isArray(q.metric_definitions)) {
    $("qualityMetricDefs").innerHTML = q.metric_definitions
      .map(
        (m) => `
        <tr>
          <td><b>${esc(m.metric)}</b></td>
          <td><code>${esc(m.field_source)}</code></td>
          <td>${esc(m.formula)}</td>
        </tr>
      `,
      )
      .join("");
  }

  if ($("qualityWarnings") && Array.isArray(q.warnings)) {
    $("qualityWarnings").innerHTML = q.warnings
      .map((w) => `<li>${esc(w)}</li>`)
      .join("");
  }

  if ($("cockpitRowSummary")) {
    $("cockpitRowSummary").textContent =
      `销量 ${fmt(q.sales_rows)} 行 · 参数 ${fmt(q.spec_rows)} 款 · 车系 ${fmt(vehicles)} 个`;
  }
  return q;
}

export function initQualityModule() {
  if (qualityInitialized) return;
  qualityInitialized = true;
}
