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
let comparisonRequest = 0;

function comparisonInput() {
  return {
    vehicle: ($("compareVehicleInput")?.value || "").trim(),
    horizon: Number($("compareHorizonSelect")?.value || 6),
    energy_type: $("energyFilter")?.value || "新能源汽车",
  };
}

function matchesInput(result) {
  const input = comparisonInput();
  return result &&
    Object.keys(input).every(key => result[key] === input[key]) &&
    result.version_key === getActiveVersion();
}

function inferFamily(algName) {
  const s = String(algName || "");
  if (
    s.includes("随机森林") ||
    s.includes("梯度提升") ||
    s.includes("XGBoost")
  ) {
    return "机器学习";
  }
  return "统计时序";
}

export async function runCompare() {
  const current = ++comparisonRequest;
  lastComparisonPayload = null;
  const input = comparisonInput();
  const { vehicle } = input;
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
      `/api/compare?${new URLSearchParams(input)}`,
      { cancelKey: "compare" },
    );
    if (current !== comparisonRequest) return;
    if (!matchesInput(d)) throw new Error("筛选条件已更改，请重新运行对比。");
    lastComparisonPayload = d;

    const rawList = d.results || d.models || [];
    const sortedModels = [...rawList].sort((a, b) => {
      const ra = a.status === "成功" ? a.rmse ?? Infinity : Infinity;
      const rb = b.status === "成功" ? b.rmse ?? Infinity : Infinity;
      return ra - rb;
    });
    const bestAlg =
      d.best_by_rmse || d.best_model || "无可用算法";
    const bestItem =
      sortedModels.find((x) => (x.algorithm || x.model) === bestAlg) ||
      {};
    const isExtrapolation = d.extrapolation_enabled ?? !d.stale;
    const totalMonths = d.history_months ?? d.months ?? d.history_values.length;
    const testMonths = d.test_months ?? 0;
    const trainMonths = d.train_months ?? Math.max(0, totalMonths - testMonths);
    const note = d.series_note || d.date_note || "";

    if (msg) {
      msg.className = isExtrapolation ? "message success" : "message warning";
      msg.textContent =
        `${d.vehicle}（${d.energy_type || "新能源汽车"}）共 ${totalMonths} 个月连续样本，` +
        (isExtrapolation
          ? `按留出验证集 RMSE 评选当前测试区间最优模型为 ${bestAlg}。${note}`
          : `末月早于当前数据集截止月，已仅执行历史留出回测（最优模型：${bestAlg}），不向未来外推。${note}`);
    }
    box?.classList.remove("hidden");

    if ($("cBest")) $("cBest").textContent = bestAlg;
    if ($("cBestRmse")) $("cBestRmse").textContent = bestItem.rmse == null ? "—" : fmt(bestItem.rmse);
    if ($("cSplit")) {
      $("cSplit").textContent = `${trainMonths} / ${testMonths} 个月`;
    }
    if ($("cHorizon")) {
      $("cHorizon").textContent = isExtrapolation
        ? `${d.horizon} 个月`
        : "仅回测";
    }
    if ($("compareProvenance")) {
      $("compareProvenance").textContent =
        `数据溯源：${d.version || "-"} · 样本截至 ${d.as_of || "-"}（最后观测 ${d.last_observation || "-"}）` +
        ` · 主表摘要 ${d.source_digest || "-"} · 参数版本 ${d.spec_revision || "baseline"}`;
    }

    const allLabels = [...d.history_labels, ...d.forecast_labels];
    const histSeries = [
      ...d.history_values,
      ...Array(d.forecast_labels.length).fill(null),
    ];
    const palette = ["#0F766E", "#D97706", "#7C3AED"];
    const validTop = sortedModels
      .filter((m) => m.status === "成功" && (m.forecast || m.forecast_values || []).length > 0)
      .slice(0, 3);
    const topModels = isExtrapolation ? validTop : [];
    const modelLines = topModels.map((m, idx) => {
      const alg = m.algorithm || m.model;
      const fvals = m.forecast || m.forecast_values || [];
      return {
        name: `${alg} (${m.family || inferFamily(alg)})`,
        values: [
          ...Array(Math.max(0, d.history_values.length - 1)).fill(null),
          d.history_values[d.history_values.length - 1],
          ...fvals,
        ],
        color: palette[idx % palette.length],
        dash: idx === 0 ? [] : [5, 4],
      };
    });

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
      $("compareTable").innerHTML = sortedModels
        .map((m, i) => {
          const alg = m.algorithm || m.model;
          const fam = m.family || inferFamily(alg);
          const fvals = m.forecast || m.forecast_values || [];
          return `
          <tr>
            <td>${m.status === "成功" ? "#" + (i + 1) : "—"}</td>
            <td><b>${esc(alg)}</b>${m.status !== "成功" ? "<br>" + esc(m.status) : ""}</td>
            <td>${renderStatusBadge(fam)}</td>
            <td>${m.mae !== null && m.mae !== undefined ? fmt(m.mae) : "-"}</td>
            <td><b>${m.rmse !== null && m.rmse !== undefined ? fmt(m.rmse) : "-"}</b></td>
            <td>${m.mape !== null && m.mape !== undefined ? `${m.mape}%` : "-"}</td>
            <td>${fvals.length ? `${fmt(fvals[0])} 辆` : esc(m.status || "仅回测")}</td>
            <td>${fvals.length ? `${fmt(fvals[fvals.length - 1])} 辆` : esc(m.status || "仅回测")}</td>
          </tr>
        `;
        })
        .join("");
    }
    renderBasisRows(
      "compareBasisTable",
      "compareBasisCount",
      d.basis_rows || d.observations,
    );
  } catch (e) {
    if (current !== comparisonRequest) return;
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
  const snapshot = lastComparisonPayload;
  if (!matchesInput(snapshot)) {
    if ($("compareMessage")) {
      $("compareMessage").className = "message error";
      $("compareMessage").textContent = "请先按当前车型、能源、期数和版本运行对比再保存。";
    }
    return;
  }
  const button = $("saveRunBtn");
  if (button) button.disabled = true;
  try {
    const saved = await request("/api/forecast-runs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ comparison: snapshot }),
    });
    if ($("compareMessage") && snapshot === lastComparisonPayload) {
      $("compareMessage").className = "message success";
      $("compareMessage").textContent =
        `已保存私有实验 #${saved.id} · ${snapshot.vehicle} · ${snapshot.version}。可从下方历史记录下载快照。`;
    }
    showToast("实验结果已保存至数据库", "success");
    await loadForecastRuns();
  } catch (e) {
    if ($("compareMessage")) {
      $("compareMessage").className = "message error";
      $("compareMessage").textContent = e.message;
    }
  } finally {
    if (button) button.disabled = false;
  }
}

export async function loadForecastRuns() {
  const currentUser = getCurrentUser();
  if (!currentUser || !$("runsTable")) return;
  const data = await request("/api/forecast-runs?compact=true");
  if (currentUser.id !== getCurrentUser()?.id) return;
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
      const statusText = r.status === "published" ? "已发布" : "私有草稿";
      const unit = r.kind === "battery" ? "GWh" : "辆";
      const verTag = r.data_version ? `<br/><small style="color:var(--text-muted)">${esc(r.data_version)}</small>` : "";
      const actionCell = isAdmin
        ? r.status === "published"
          ? `<button class="tiny-danger" data-unpublish-run="${r.id}">撤回发布</button>`
          : r.integrity_error ? "" : `<button class="tiny-action" data-publish-run="${r.id}">发布给只读用户</button>`
        : '<span style="color:var(--text-muted)">只读</span>';
      return `
        <tr>
          <td>#${r.id}</td>
          <td>${esc(r.vehicle)}${verTag}</td>
          <td>${r.config?.stale ? "仅回测" : r.horizon + " 个月"}</td>
          <td>${esc(r.algorithm)}</td>
          <td>RMSE ${m.rmse == null ? "—" : fmt(m.rmse) + " " + unit}${m.mape != null ? " / MAPE " + fmt(m.mape) + "%" : ""}</td>
          <td>${esc(r.username)}</td>
          <td>${renderStatusBadge(statusText)}</td>
          <td>${esc(r.created_at)}</td>
          <td>
            ${r.integrity_error ? "快照校验失败" : `
            <a class="tiny-action" href="/web/#/reports?id=${r.id}">${r.summary_only ? "仅摘要" : "详情"}</a>
            <button class="tiny-action" data-file="xlsx" data-run="${r.id}">快照 Excel</button>
            <button class="tiny-action" data-file="md" data-run="${r.id}">快照 Markdown</button>
            `}
            ${actionCell}
          </td>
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

  for (const [id, ext, file] of [
    ["exportXlsxBtn", "xlsx", "export.xlsx"],
    ["exportMdBtn", "md", "report.md"],
  ]) {
    $(id)?.addEventListener("click", async () => {
      const input = comparisonInput();
      if (!matchesInput(lastComparisonPayload)) {
        showToast("筛选已变更，请先重新运行对比。", "error");
        return;
      }
      try {
        await downloadWithAuth(
          `/api/experiment/${file}?${new URLSearchParams(input)}`,
          `experiment_${input.vehicle}_${input.horizon}m.${ext}`,
        );
      } catch (e) {
        showToast(e.message, "error");
      }
    });
  }

  $("runsTable")?.addEventListener("click", async (e) => {
    const button = e.target.closest("button");
    if (!button || button.disabled) return;
    const { file, run, publishRun, unpublishRun } = button.dataset;
    button.disabled = true;
    try {
      if (file && run) {
        const asset = file === "xlsx" ? "export.xlsx" : "report.md";
        await downloadWithAuth(
          `/api/forecast-runs/${run}/${asset}`,
          `nev_run_${run}.${file}`,
        );
      } else if (publishRun || unpublishRun) {
        await request(`/api/admin/forecast-runs/${publishRun || unpublishRun}/publish`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ published: Boolean(publishRun) }),
        });
        await loadForecastRuns();
      }
    } catch (e) {
      showToast(e.message, "error");
    } finally {
      button.disabled = false;
    }
  });
}
