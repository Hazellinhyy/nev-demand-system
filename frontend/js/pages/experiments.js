import {
  $,
  esc,
  fmt,
  renderBasisRows,
  renderStatusBadge,
  showToast,
} from "../components/dom.js";
import { drawLine } from "../components/chart.js";
import {
  downloadWithAuth,
  getActiveVersion,
  request,
} from "../api/client.js";
import { getCurrentUser, openAuthModal } from "../auth/session.js";

let lastComparisonPayload = null;
let experimentsInitialized = false;

export async function runCompare() {
  const vehicle = ($("compareVehicleInput")?.value || "").trim();
  const horizon = Number($("compareHorizonSelect")?.value || 6);
  const msg = $("compareMessage");
  const box = $("compareResult");

  if (!vehicle) {
    if (msg) {
      msg.className = "message error";
      msg.textContent = "请输入要进行多模型对比实验的车型名称。";
    }
    box?.classList.add("hidden");
    return;
  }

  if (msg) {
    msg.className = "message";
    msg.textContent = `正在对 ${vehicle} 运行统计模型与机器学习模型对比实验…`;
  }

  try {
    const d = await request(
      `/api/compare?vehicle=${encodeURIComponent(vehicle)}&horizon=${horizon}`,
      { cancelKey: "compare" },
    );
    lastComparisonPayload = d;
    const note = d.series_note ? ` ${d.series_note}` : "";
    if (msg) {
      msg.className = d.extrapolation_enabled
        ? "message success"
        : "message warning";
      msg.textContent =
        `${d.vehicle}（${d.maker} · ${d.energy_type}）共 ${d.months} 个月连续样本，` +
        (d.extrapolation_enabled
          ? `按留出验证集 RMSE 评选最优模型为 ${d.best_model}。${note}`
          : `末月早于当前数据集截止月，已仅执行历史留出回测（最优模型：${d.best_model}），不向未来外推。${note}`);
    }
    box?.classList.remove("hidden");

    const best = d.models[0];
    if ($("cBest")) $("cBest").textContent = d.best_model;
    if ($("cBestRmse")) $("cBestRmse").textContent = fmt(best.rmse);
    if ($("cSplit")) {
      $("cSplit").textContent = `${d.train_months} / ${d.test_months} 个月`;
    }
    if ($("cHorizon")) {
      $("cHorizon").textContent = d.extrapolation_enabled
        ? `${d.horizon} 个月`
        : "仅回测";
    }

    const allLabels = [...d.history_labels, ...d.forecast_labels];
    const histSeries = [
      ...d.history_values,
      ...Array(d.forecast_labels.length).fill(null),
    ];
    const palette = ["#0F766E", "#D97706", "#7C3AED"];
    const topModels = d.extrapolation_enabled ? d.models.slice(0, 3) : [];
    const modelLines = topModels.map((m, idx) => ({
      name: `${m.model} (${m.family})`,
      values: [
        ...Array(Math.max(0, d.history_values.length - 1)).fill(null),
        d.history_values[d.history_values.length - 1],
        ...m.forecast_values,
      ],
      color: palette[idx % palette.length],
      dash: idx === 0 ? [] : [5, 4],
    }));

    drawLine(
      "compareChart",
      allLabels,
      [
        { name: "历史销量", values: histSeries, color: "#2563EB", width: 2.5 },
        ...modelLines,
      ],
      { containerId: "compareResult" },
    );

    if ($("compareTable")) {
      $("compareTable").innerHTML = d.models
        .map(
          (m, i) => `
          <tr>
            <td>#${i + 1}</td>
            <td>${esc(m.model)}</td>
            <td>${renderStatusBadge(m.family)}</td>
            <td>${fmt(m.mae)}</td>
            <td><b>${fmt(m.rmse)}</b></td>
            <td>${m.mape !== null && m.mape !== undefined ? `${m.mape}%` : "-"}</td>
            <td>${m.forecast_values.length ? `${fmt(m.forecast_values[0])} 辆` : "仅回测"}</td>
            <td>${m.forecast_values.length ? `${fmt(m.forecast_values[m.forecast_values.length - 1])} 辆` : "仅回测"}</td>
          </tr>
        `,
        )
        .join("");
    }
    renderBasisRows("compareBasisTable", "compareBasisCount", d.basis_rows);
  } catch (e) {
    box?.classList.add("hidden");
    if (msg) {
      msg.className = "message error";
      msg.textContent = e.message;
    }
  }
}

export async function saveCurrentRun() {
  const currentUser = getCurrentUser();
  if (!currentUser) {
    openAuthModal("login");
    return;
  }
  if (!lastComparisonPayload) {
    if ($("compareMessage")) {
      $("compareMessage").className = "message error";
      $("compareMessage").textContent = "请先运行一次多模型对比实验再保存。";
    }
    return;
  }
  const best = lastComparisonPayload.models[0];
  try {
    await request("/api/forecast-runs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        vehicle: lastComparisonPayload.vehicle,
        energy_type: lastComparisonPayload.energy_type,
        horizon: lastComparisonPayload.horizon,
        algorithm: lastComparisonPayload.best_model,
        metrics: { mae: best.mae, rmse: best.rmse, mape: best.mape },
        result: {
          forecast_labels: lastComparisonPayload.forecast_labels,
          best_forecast: best.forecast_values,
          data_version: getActiveVersion(),
          latest_month:
            lastComparisonPayload.history_labels[
              lastComparisonPayload.history_labels.length - 1
            ],
        },
      }),
    });
    if ($("compareMessage")) {
      $("compareMessage").className = "message success";
      $("compareMessage").textContent =
        `已将 ${lastComparisonPayload.vehicle} 的实验结果保存至数据库（当前状态：私有，可由管理员发布）。`;
    }
    showToast("实验结果已保存至数据库", "success");
    await loadForecastRuns();
  } catch (e) {
    if ($("compareMessage")) {
      $("compareMessage").className = "message error";
      $("compareMessage").textContent = e.message;
    }
  }
}

export async function loadForecastRuns() {
  const currentUser = getCurrentUser();
  if (!currentUser || !$("runsTable")) return;
  const data = await request("/api/forecast-runs");
  const isAdmin = currentUser.role === "admin";
  if (!data.items.length) {
    $("runsTable").innerHTML =
      `<tr><td colspan="9" style="text-align:center;color:var(--text-muted)">${
        currentUser.role === "viewer"
          ? "暂无管理员已发布的预测实验结果"
          : "暂无已保存的预测实验记录"
      }</td></tr>`;
    return;
  }
  $("runsTable").innerHTML = data.items
    .map((r) => {
      const m = r.metrics || {};
      const statusText = r.status === "published" ? "已发布(公开)" : "私有草稿";
      const actionCell = isAdmin
        ? r.status === "published"
          ? `<button class="tiny-danger" data-unpublish-run="${r.id}">撤回发布</button>`
          : `<button class="tiny-action" data-publish-run="${r.id}">发布给访客</button>`
        : '<span style="color:var(--text-muted)">只读</span>';
      return `
        <tr>
          <td>#${r.id}</td>
          <td>${esc(r.vehicle)}</td>
          <td>${r.horizon} 个月</td>
          <td>${esc(r.algorithm)}</td>
          <td>RMSE: ${fmt(m.rmse)} / MAPE: ${m.mape ?? "-"}%</td>
          <td>${esc(r.username)}</td>
          <td>${renderStatusBadge(statusText)}</td>
          <td>${esc(r.created_at)}</td>
          <td>${actionCell}</td>
        </tr>
      `;
    })
    .join("");
}

export function initExperimentsModule() {
  if (experimentsInitialized) return;
  experimentsInitialized = true;

  $("compareBtn")?.addEventListener("click", runCompare);
  $("saveRunBtn")?.addEventListener("click", saveCurrentRun);

  $("exportXlsxBtn")?.addEventListener("click", async () => {
    const vehicle = ($("compareVehicleInput")?.value || "").trim() || "Model Y";
    const horizon = Number($("compareHorizonSelect")?.value || 6);
    try {
      await downloadWithAuth(
        `/api/experiment/export.xlsx?vehicle=${encodeURIComponent(vehicle)}&horizon=${horizon}`,
        `experiment_${vehicle}_${horizon}m.xlsx`,
      );
    } catch (e) {
      if ($("compareMessage")) {
        $("compareMessage").className = "message error";
        $("compareMessage").textContent = e.message;
      }
    }
  });

  $("exportMdBtn")?.addEventListener("click", async () => {
    const vehicle = ($("compareVehicleInput")?.value || "").trim() || "Model Y";
    const horizon = Number($("compareHorizonSelect")?.value || 6);
    try {
      await downloadWithAuth(
        `/api/experiment/report.md?vehicle=${encodeURIComponent(vehicle)}&horizon=${horizon}`,
        `report_${vehicle}_${horizon}m.md`,
      );
    } catch (e) {
      if ($("compareMessage")) {
        $("compareMessage").className = "message error";
        $("compareMessage").textContent = e.message;
      }
    }
  });

  $("runsTable")?.addEventListener("click", async (e) => {
    const pub = e.target.getAttribute("data-publish-run");
    const unpub = e.target.getAttribute("data-unpublish-run");
    if (!pub && !unpub) return;
    const id = pub || unpub;
    await request(`/api/admin/forecast-runs/${id}/publish`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ published: Boolean(pub) }),
    });
    await loadForecastRuns();
  });
}
