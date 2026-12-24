import { $, esc, fmt, renderBasisRows } from "../components/dom.js";
import { drawLine } from "../components/chart.js";
import { request } from "../api/client.js";

let forecastInitialized = false;

export async function runForecast() {
  const vehicle = ($("vehicleInput")?.value || "").trim();
  const horizon = Number($("horizonSelect")?.value || 6);
  const msg = $("forecastMessage");
  const box = $("forecastResult");

  if (!vehicle) {
    if (msg) {
      msg.className = "message error";
      msg.textContent = "请先输入或选择车型名称。";
    }
    box?.classList.add("hidden");
    return;
  }

  if (msg) {
    msg.className = "message";
    msg.textContent = `正在训练 ${vehicle} 的时间序列模型并生成未来 ${horizon} 个月预测…`;
  }

  try {
    const d = await request(
      `/api/forecast?vehicle=${encodeURIComponent(vehicle)}&horizon=${horizon}&energy_type=${encodeURIComponent($("energyFilter")?.value || "")}`,
      { cancelKey: "forecast" },
    );
    const modelName = d.selected_model || d.model || "-";
    const monthsCount = d.months ?? (d.history_values ? d.history_values.length : 0);
    const note = d.series_note || d.date_note || "";
    if (msg) {
      msg.className = "message success";
      msg.textContent = `${d.vehicle}（${d.maker || "-"}，${d.energy_type || "新能源汽车"}）共 ${monthsCount} 个月连续样本（${note}），已按验证集自动优选 ${modelName}。`;
    }
    box?.classList.remove("hidden");

    if ($("fModel")) $("fModel").textContent = modelName;
    if ($("fMAE")) $("fMAE").textContent = d.metrics?.mae ?? "-";
    if ($("fRMSE")) $("fRMSE").textContent = d.metrics?.rmse ?? "-";
    if ($("fMAPE")) {
      $("fMAPE").textContent =
        d.metrics?.mape !== null && d.metrics?.mape !== undefined
          ? `${d.metrics.mape}%`
          : "-";
    }
    if ($("forecastProvenance")) {
      $("forecastProvenance").textContent =
        `数据溯源：${d.version || "-"} · 样本截至 ${d.as_of || "-"}（最后观测 ${d.last_observation || "-"}）` +
        ` · 主表摘要 ${d.source_digest || "-"} · 参数版本 ${d.spec_revision || "baseline"}`;
    }

    const allLabels = [...d.history_labels, ...d.forecast_labels];
    const histSeries = [
      ...d.history_values,
      ...Array(d.forecast_values.length).fill(null),
    ];
    const predSeries = [
      ...Array(Math.max(0, d.history_values.length - 1)).fill(null),
      d.history_values[d.history_values.length - 1],
      ...d.forecast_values,
    ];

    drawLine(
      "forecastChart",
      allLabels,
      [
        { name: "历史销量", values: histSeries, color: "#2563EB" },
        {
          name: "预测销量",
          values: predSeries,
          color: "#0F766E",
          dash: [6, 4],
        },
      ],
      { containerId: "forecastResult" },
    );

    if ($("forecastPoints")) {
      $("forecastPoints").innerHTML = d.forecast_labels
        .map(
          (m, i) =>
            `<div><span>${esc(m)}</span><b>${fmt(d.forecast_values[i])} 辆</b></div>`,
        )
        .join("");
    }
    renderBasisRows(
      "forecastBasisTable",
      "forecastBasisCount",
      d.basis_rows || d.observations,
    );
  } catch (e) {
    box?.classList.add("hidden");
    if (msg) {
      msg.className = "message error";
      msg.textContent = e.message;
    }
  }
}

export function initForecastModule() {
  if (forecastInitialized) return;
  forecastInitialized = true;

  $("forecastBtn")?.addEventListener("click", runForecast);
}
