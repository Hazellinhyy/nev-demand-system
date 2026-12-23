import { $, esc, fmt, showToast } from "../components/dom.js";
import {
  getActiveVersion,
  setActiveVersion,
  request,
} from "../api/client.js";

let versionMeta = { baseline: "2026-05", extended: "2026-05" };
let dashboardInitialized = false;

export function getVersionMeta() {
  return versionMeta;
}

export function renderOverviewKpis(ov) {
  if (!ov) return;
  if ($("kpiTotal")) $("kpiTotal").textContent = fmt(ov.total_sales);
  if ($("kpiVehicles")) $("kpiVehicles").textContent = fmt(ov.vehicle_count);
  if ($("kpiMakers")) $("kpiMakers").textContent = fmt(ov.maker_count);
  if ($("kpiLatest")) $("kpiLatest").textContent = fmt(ov.latest_sales);
  if ($("kpiLatestRange")) {
    $("kpiLatestRange").textContent =
      `${ov.start_month} 至 ${ov.latest_month}（共 ${ov.month_count} 个月）`;
  }
  if ($("kpiRatio")) {
    $("kpiRatio").textContent = `参数能源关联率 ${ov.energy_matched_ratio}%`;
  }
  if ($("cockpitMonthSpan")) {
    $("cockpitMonthSpan").textContent =
      `${ov.start_month} ~ ${ov.latest_month}（${ov.month_count} 个月）`;
  }
  if ($("cockpitMatchRate")) {
    $("cockpitMatchRate").textContent =
      `${ov.energy_matched_ratio}% 销量具备确切动力依据`;
  }
}

export async function loadVersions() {
  versionMeta = await request("/api/versions");
  const activeVersion = getActiveVersion();
  if ($("dataVersion")) {
    $("dataVersion").value = activeVersion;
  }
  const latest =
    activeVersion === "extended" ? versionMeta.extended : versionMeta.baseline;
  const specExtra = Number(versionMeta.approved_specs || 0);
  if ($("versionHint")) {
    $("versionHint").textContent =
      activeVersion === "extended"
        ? `当前使用：自动更新版（已入库销量至 ${latest}；汽车之家已校验入库增量配置 ${fmt(specExtra)} 款，自动与原始主表隔离存放）`
        : `当前使用：清洗主表（固定截至 ${versionMeta.baseline}，不含后续自动更新月份与新增配置快照）`;
  }

  if ($("cockpitVersionPill")) {
    $("cockpitVersionPill").className =
      activeVersion === "extended" ? "tag blue" : "tag";
    $("cockpitVersionPill").textContent =
      activeVersion === "extended"
        ? `自动更新版 (${latest})`
        : `清洗主表 (${versionMeta.baseline})`;
  }
  if ($("cockpitSpecSummary")) {
    $("cockpitSpecSummary").textContent =
      activeVersion === "extended"
        ? `主表 9,851 款 + 增量 ${fmt(specExtra)} 款`
        : "清洗主表 9,851 款 × 1,689 列";
  }
  if ($("topHealthBadge")) {
    $("topHealthBadge").textContent =
      activeVersion === "extended"
        ? `数据源正常 · 自动更新版 (${latest})`
        : `数据源正常 · 清洗主表 (${versionMeta.baseline})`;
  }
  return versionMeta;
}

export async function loadQuality() {
  const q = await request("/api/data-quality");
  const cells = [
    ["销量记录行数", fmt(q.sales_rows)],
    ["参数配置行数", fmt(q.spec_rows)],
    ["时间跨度", `${q.month_range[0]} ~ ${q.month_range[1]}`],
    ["覆盖月份数", `${fmt(q.month_count)} 个月`],
    ["独立车型数", fmt(q.unique_vehicles)],
    ["生产厂商数", fmt(q.unique_makers)],
    ["能源匹配率", `${q.energy_matched_ratio}%`],
    ["同月多排名组数", fmt(q.duplicate_keys)],
  ];
  if ($("qualityGrid")) {
    $("qualityGrid").innerHTML = cells
      .map(
        ([k, v]) => `<div class="quality-item"><small>${k}</small><b>${v}</b></div>`,
      )
      .join("");
  }
  if ($("qualityWarnings")) {
    $("qualityWarnings").innerHTML = q.warnings
      .map((w) => `<li>${esc(w)}</li>`)
      .join("");
  }
  if ($("cockpitRowSummary")) {
    $("cockpitRowSummary").textContent =
      `销量 ${fmt(q.sales_rows)} 行 · 参数 ${fmt(q.spec_rows)} 款 · 车系 ${fmt(q.unique_vehicles)} 个`;
  }
  return q;
}

export function initDashboardModule({ onVersionChanged } = {}) {
  if (dashboardInitialized) return;
  dashboardInitialized = true;

  $("dataVersion")?.addEventListener("change", async () => {
    const ver = setActiveVersion($("dataVersion").value);
    if (typeof onVersionChanged === "function") {
      await onVersionChanged(ver);
    }
    showToast(
      ver === "extended"
        ? "已切换至自动更新版数据集"
        : "已切换至清洗主表数据集",
      "info",
    );
  });
}
