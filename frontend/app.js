const $ = (id) => document.getElementById(id);
const fmt = (n) => Number(n || 0).toLocaleString("zh-CN");

let authMode = "login";
let authToken = localStorage.getItem("nev_auth_token") || "";
let currentUser = null;
let lastComparisonPayload = null;
let activeVersion = sessionStorage.getItem("nev-version") || "extended";
let versionMeta = { baseline: "2026-05", extended: "2026-05" };
let pollTimer = null;
let specPage = 1;

// 缓存最近一次图表与排行榜数据，支持窗口缩放/侧栏折叠重绘与页内即时筛选
let cachedTopItems = [];
let cachedMonthlyChart = null;
let cachedForecastChart = null;
let cachedCompareChart = null;

function esc(value) {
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

function showToast(text, type = "info") {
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

function statusBadgeClass(stateText) {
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

function renderStatusBadge(text) {
  const label = String(text ?? "-");
  return `<span class="status-badge ${statusBadgeClass(label)}">${esc(label)}</span>`;
}

function renderBasisRows(tableId, countId, rows) {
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
        <td>${esc(r.year_month)}</td>
        <td>${esc(r.rank)}</td>
        <td>${esc(r.maker)}</td>
        <td><b>${fmt(r.sales)}</b></td>
        <td>${renderStatusBadge(r.energy_type)}</td>
        <td>${esc(r.energy_Rule || r.energy_evidence)}</td>
      </tr>
    `,
    )
    .join("");
}

function handleExpiredSession() {
  if (!authToken) return;
  authToken = "";
  currentUser = null;
  localStorage.removeItem("nev_auth_token");
  applyRoleUI();
  if ($("authModal")) {
    $("authModal").classList.remove("hidden");
  }
  if ($("authMessage")) {
    $("authMessage").className = "message error";
    $("authMessage").textContent = "登录会话已过期或失效，请重新登录。";
  }
  showToast("登录状态已过期，请重新登录", "warning");
}

async function request(url, options = {}) {
  const headers = {
    ...(options.headers || {}),
    "X-NEV-Version": activeVersion,
  };
  if (authToken) {
    headers.Authorization = `Bearer ${authToken}`;
  }
  const res = await fetch(url, { ...options, headers });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 401 && authToken && !url.includes("/api/auth/login")) {
      handleExpiredSession();
    }
    throw new Error(data.detail || `请求失败 (${res.status})`);
  }
  return data;
}

function drawLine(canvasId, labels, seriesList) {
  const canvas = $(canvasId);
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  if (!rect.width || !rect.height) return;
  canvas.width = rect.width * dpr;
  canvas.height = rect.height * dpr;
  ctx.scale(dpr, dpr);

  const w = rect.width;
  const h = rect.height;
  const pad = { l: 64, r: 24, t: 28, b: 36 };
  ctx.clearRect(0, 0, w, h);

  const values = seriesList
    .flatMap((s) => s.values)
    .filter((v) => v !== null && v !== undefined && Number.isFinite(v));
  if (!values.length || !labels.length) {
    ctx.fillStyle = "#64748B";
    ctx.font = "13px sans-serif";
    ctx.textAlign = "center";
    ctx.fillText("暂无可绘制的序列数据", w / 2, h / 2);
    return;
  }
  const minV = 0;
  const maxV = Math.max(...values) * 1.12 || 1;
  const plotW = Math.max(10, w - pad.l - pad.r);
  const plotH = Math.max(10, h - pad.t - pad.b);

  ctx.strokeStyle = "#E2E8F0";
  ctx.fillStyle = "#64748B";
  ctx.font = "11px sans-serif";
  ctx.lineWidth = 1;

  for (let i = 0; i <= 4; i++) {
    const y = pad.t + (plotH * i) / 4;
    const val = Math.round(maxV - ((maxV - minV) * i) / 4);
    ctx.beginPath();
    ctx.moveTo(pad.l, y);
    ctx.lineTo(w - pad.r, y);
    ctx.stroke();
    ctx.textAlign = "right";
    ctx.fillText(fmt(val), pad.l - 8, y + 4);
  }

  const step = Math.max(1, Math.floor(labels.length / 7));
  ctx.textAlign = "center";
  labels.forEach((lab, i) => {
    if (i % step !== 0 && i !== labels.length - 1) return;
    const x = pad.l + (plotW * i) / Math.max(1, labels.length - 1);
    ctx.fillText(lab, x, h - 10);
  });

  seriesList.forEach((s) => {
    ctx.strokeStyle = s.color;
    ctx.lineWidth = s.width || 2.3;
    ctx.setLineDash(s.dash || []);
    ctx.beginPath();
    let started = false;
    s.values.forEach((v, i) => {
      if (v === null || v === undefined) return;
      const x = pad.l + (plotW * i) / Math.max(1, labels.length - 1);
      const y = pad.t + plotH - ((v - minV) / (maxV - minV)) * plotH;
      if (!started) {
        ctx.moveTo(x, y);
        started = true;
      } else {
        ctx.lineTo(x, y);
      }
    });
    ctx.stroke();
    ctx.setLineDash([]);
  });

  let lx = pad.l;
  ctx.textAlign = "left";
  ctx.font = "600 11px sans-serif";
  seriesList.forEach((s) => {
    ctx.fillStyle = s.color;
    ctx.fillRect(lx, 7, 14, 4);
    ctx.fillStyle = "#334155";
    ctx.fillText(s.name, lx + 20, 13);
    lx += ctx.measureText(s.name).width + 44;
  });
}

function redrawCachedCharts() {
  if (cachedMonthlyChart) {
    drawLine("monthlyChart", cachedMonthlyChart.labels, cachedMonthlyChart.series);
  }
  if (cachedForecastChart && !$("forecastResult").classList.contains("hidden")) {
    drawLine("forecastChart", cachedForecastChart.labels, cachedForecastChart.series);
  }
  if (cachedCompareChart && !$("compareResult").classList.contains("hidden")) {
    drawLine("compareChart", cachedCompareChart.labels, cachedCompareChart.series);
  }
}

function renderTopTable() {
  const kw = ($("topSearchInput")?.value || "").trim().toLowerCase();
  const filtered = kw
    ? cachedTopItems.filter(
        (x) =>
          String(x.vehicle || "").toLowerCase().includes(kw) ||
          String(x.maker || "").toLowerCase().includes(kw) ||
          String(x.energy_type || "").toLowerCase().includes(kw),
      )
    : cachedTopItems;

  if (!filtered.length) {
    $("topTable").innerHTML =
      '<tr><td colspan="5" style="text-align:center;color:var(--text-muted)">未找到匹配的排行榜车型记录</td></tr>';
    return;
  }

  $("topTable").innerHTML = filtered
    .map(
      (x) => `
      <tr>
        <td>#${x.rank}</td>
        <td>${esc(x.vehicle)}</td>
        <td>${esc(x.maker)}</td>
        <td>${renderStatusBadge(x.energy_type)}</td>
        <td><b>${fmt(x.sales)}</b></td>
      </tr>
    `,
    )
    .join("");
}

function applyRoleUI() {
  const role = currentUser ? currentUser.role : null;
  const roleMap = {
    admin: "管理员",
    analyst: "数据分析员",
    viewer: "只读访客",
  };

  if ($("roleBadge")) {
    const cls = role || "guest";
    $("roleBadge").className = `role-pill ${cls}`;
    $("roleBadge").textContent = role ? roleMap[role] || role : "访客只读";
  }

  if (currentUser) {
    $("userLabel").textContent =
      `${currentUser.username}（${roleMap[role] || role}）`;
    $("openAuthBtn").classList.add("hidden");
    $("logoutBtn").classList.remove("hidden");
  } else {
    $("userLabel").textContent = "未登录（访客只读）";
    $("openAuthBtn").classList.remove("hidden");
    $("logoutBtn").classList.add("hidden");
  }

  if ($("permissionBanner")) {
    if (!role) {
      $("permissionBanner").classList.remove("hidden");
      $("permissionBannerText").textContent =
        "当前为访客只读模式：可浏览市场总览、能源结构与数据质量看板；登录后可使用单车销量预测、8 算法统一对比、实验导出及数据集管理。";
      if ($("bannerLoginBtn")) $("bannerLoginBtn").classList.remove("hidden");
    } else if (role === "viewer") {
      $("permissionBanner").classList.remove("hidden");
      $("permissionBannerText").textContent =
        "当前账号为只读访客（viewer）：可浏览市场总览与管理员已发布的对比实验记录；如需运行预测或上传数据集，请联系管理员提升为数据分析员（analyst）。";
      if ($("bannerLoginBtn")) $("bannerLoginBtn").classList.add("hidden");
    } else {
      $("permissionBanner").classList.add("hidden");
    }
  }

  document.querySelectorAll("[data-roles]").forEach((el) => {
    const allowed = el.dataset.roles
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    if (role && allowed.includes(role)) {
      el.classList.remove("hidden");
    } else {
      el.classList.add("hidden");
    }
  });
}

async function restoreSession() {
  if (!authToken) {
    currentUser = null;
    applyRoleUI();
    return;
  }
  try {
    currentUser = await request("/api/auth/me");
  } catch {
    authToken = "";
    currentUser = null;
    localStorage.removeItem("nev_auth_token");
  }
  applyRoleUI();
}

async function refreshRoleSections() {
  if (!currentUser) return;
  const role = currentUser.role;
  if (role === "admin" || role === "analyst") {
    await loadVehicles();
    if (!$("compareVehicleInput").value) {
      $("compareVehicleInput").value = "Model Y";
    }
    await Promise.all([runCompare(), loadDatasets(), loadForecastRuns()]);
  } else if (role === "viewer") {
    await loadForecastRuns();
  }
  if (role === "admin") {
    await Promise.all([
      loadUsers(),
      loadUpdates(),
      loadSpecPages(1),
      loadHistoryCenter(),
    ]);
  }
}

async function refreshDashboard() {
  const energy = $("energyFilter").value || "新能源汽车";
  const [ov, monthly, dist, top] = await Promise.all([
    request(`/api/overview?energy_type=${encodeURIComponent(energy)}`),
    request(`/api/monthly?energy_type=${encodeURIComponent(energy)}`),
    request("/api/energy-distribution"),
    request(`/api/top?energy_type=${encodeURIComponent(energy)}&limit=10`),
  ]);

  $("kpiTotal").textContent = fmt(ov.total_sales);
  $("kpiVehicles").textContent = fmt(ov.vehicle_count);
  $("kpiMakers").textContent = fmt(ov.maker_count);
  $("kpiLatest").textContent = fmt(ov.latest_sales);
  $("kpiLatestRange").textContent =
    `${ov.start_month} 至 ${ov.latest_month}（共 ${ov.month_count} 个月）`;
  $("kpiRatio").textContent = `参数能源关联率 ${ov.energy_matched_ratio}%`;

  if ($("cockpitMonthSpan")) {
    $("cockpitMonthSpan").textContent = `${ov.start_month} ~ ${ov.latest_month}（${ov.month_count} 个月）`;
  }
  if ($("cockpitMatchRate")) {
    $("cockpitMatchRate").textContent = `${ov.energy_matched_ratio}% 销量具备确切动力依据`;
  }

  cachedMonthlyChart = {
    labels: monthly.labels,
    series: [{ name: `${energy}月销量`, values: monthly.values, color: "#2563EB" }],
  };
  drawLine("monthlyChart", cachedMonthlyChart.labels, cachedMonthlyChart.series);

  const maxEnergy = Math.max(...dist.items.map((x) => x.sales), 1);
  $("energyBars").innerHTML = dist.items
    .slice(0, 7)
    .map((item) => {
      const pct = ((item.sales / maxEnergy) * 100).toFixed(1);
      return `
        <div class="bar-item">
          <div class="bar-name" title="${esc(item.energy_type)}">${esc(item.energy_type)}</div>
          <div class="bar-track"><div class="bar-fill" style="width:${pct}%"></div></div>
          <div class="bar-value">${fmt(item.sales)}</div>
        </div>
      `;
    })
    .join("");

  $("topMonthTag").textContent = `${top.month} · ${energy}`;
  cachedTopItems = top.items || [];
  renderTopTable();
}

async function loadVehicles() {
  const energy = $("energyFilter").value || "新能源汽车";
  const data = await request(
    `/api/vehicles?energy_type=${encodeURIComponent(energy)}&limit=120`,
  );
  $("vehicleList").innerHTML = data.items
    .map(
      (v) =>
        `<option value="${esc(v.vehicle)}">${esc(v.maker)} · 累计 ${fmt(v.total_sales)} 辆 (${v.months}个月)</option>`,
    )
    .join("");
  if (!$("vehicleInput").value && data.items.length) {
    $("vehicleInput").value = data.items[0].vehicle;
  }
}

async function runForecast() {
  const vehicle = $("vehicleInput").value.trim();
  const horizon = Number($("horizonSelect").value || 6);
  const msg = $("forecastMessage");
  const box = $("forecastResult");

  if (!vehicle) {
    msg.className = "message error";
    msg.textContent = "请先输入或选择车型名称。";
    box.classList.add("hidden");
    return;
  }
  msg.className = "message";
  msg.textContent = `正在训练 ${vehicle} 的时间序列模型并生成未来 ${horizon} 个月预测…`;

  try {
    const d = await request(
      `/api/forecast?vehicle=${encodeURIComponent(vehicle)}&horizon=${horizon}`,
    );
    const note = d.series_note ? `（${d.series_note}）` : "";
    msg.className = "message success";
    msg.textContent = `${d.vehicle}（${d.maker}，${d.energy_type}）共 ${d.months} 个月样本${note}，已按验证集自动优选 ${d.selected_model}。`;
    box.classList.remove("hidden");

    $("fModel").textContent = d.selected_model;
    $("fMAE").textContent = d.metrics.mae ?? "-";
    $("fRMSE").textContent = d.metrics.rmse ?? "-";
    $("fMAPE").textContent =
      d.metrics.mape !== null && d.metrics.mape !== undefined
        ? `${d.metrics.mape}%`
        : "-";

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

    cachedForecastChart = {
      labels: allLabels,
      series: [
        { name: "历史销量", values: histSeries, color: "#2563EB" },
        {
          name: "预测销量",
          values: predSeries,
          color: "#0F766E",
          dash: [6, 4],
        },
      ],
    };
    drawLine("forecastChart", cachedForecastChart.labels, cachedForecastChart.series);

    $("forecastPoints").innerHTML = d.forecast_labels
      .map(
        (m, i) => `<div><span>${esc(m)}</span><b>${fmt(d.forecast_values[i])} 辆</b></div>`,
      )
      .join("");
    renderBasisRows("forecastBasisTable", "forecastBasisCount", d.basis_rows);
  } catch (e) {
    box.classList.add("hidden");
    msg.className = "message error";
    msg.textContent = e.message;
  }
}

async function runCompare() {
  const vehicle = $("compareVehicleInput").value.trim();
  const horizon = Number($("compareHorizonSelect").value || 6);
  const msg = $("compareMessage");
  const box = $("compareResult");

  if (!vehicle) {
    msg.className = "message error";
    msg.textContent = "请输入要进行多模型对比实验的车型名称。";
    box.classList.add("hidden");
    return;
  }

  msg.className = "message";
  msg.textContent = `正在对 ${vehicle} 运行统计模型与机器学习模型对比实验…`;

  try {
    const d = await request(
      `/api/compare?vehicle=${encodeURIComponent(vehicle)}&horizon=${horizon}`,
    );
    lastComparisonPayload = d;
    const note = d.series_note ? ` ${d.series_note}` : "";
    msg.className = d.extrapolation_enabled ? "message success" : "message warning";
    msg.textContent =
      `${d.vehicle}（${d.maker} · ${d.energy_type}）共 ${d.months} 个月连续样本，` +
      (d.extrapolation_enabled
        ? `按留出验证集 RMSE 评选最优模型为 ${d.best_model}。${note}`
        : `末月早于当前数据集截止月，已仅执行历史留出回测（最优模型：${d.best_model}），不向未来外推。${note}`);
    box.classList.remove("hidden");

    const best = d.models[0];
    $("cBest").textContent = d.best_model;
    $("cBestRmse").textContent = fmt(best.rmse);
    $("cSplit").textContent = `${d.train_months} / ${d.test_months} 个月`;
    $("cHorizon").textContent = d.extrapolation_enabled
      ? `${d.horizon} 个月`
      : "仅回测";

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

    cachedCompareChart = {
      labels: allLabels,
      series: [
        { name: "历史销量", values: histSeries, color: "#2563EB", width: 2.5 },
        ...modelLines,
      ],
    };
    drawLine("compareChart", cachedCompareChart.labels, cachedCompareChart.series);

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
    renderBasisRows("compareBasisTable", "compareBasisCount", d.basis_rows);
  } catch (e) {
    box.classList.add("hidden");
    msg.className = "message error";
    msg.textContent = e.message;
  }
}

async function saveCurrentRun() {
  if (!currentUser) {
    $("authModal").classList.remove("hidden");
    return;
  }
  if (!lastComparisonPayload) {
    $("compareMessage").className = "message error";
    $("compareMessage").textContent = "请先运行一次多模型对比实验再保存。";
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
          data_version: activeVersion,
          latest_month:
            lastComparisonPayload.history_labels[
              lastComparisonPayload.history_labels.length - 1
            ],
        },
      }),
    });
    $("compareMessage").className = "message success";
    $("compareMessage").textContent =
      `已将 ${lastComparisonPayload.vehicle} 的实验结果保存至数据库（当前状态：私有，可由管理员发布）。`;
    showToast("实验结果已保存至数据库", "success");
    await loadForecastRuns();
  } catch (e) {
    $("compareMessage").className = "message error";
    $("compareMessage").textContent = e.message;
  }
}

async function loadForecastRuns() {
  if (!currentUser) return;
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

async function downloadWithAuth(url, fallbackFilename) {
  const res = await fetch(url, {
    headers: {
      ...(authToken ? { Authorization: `Bearer ${authToken}` } : {}),
      "X-NEV-Version": activeVersion,
    },
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    if (res.status === 401 && authToken) {
      handleExpiredSession();
    }
    throw new Error(data.detail || `导出失败 (${res.status})`);
  }
  const blob = await res.blob();
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = fallbackFilename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(link.href);
  showToast(`已导出 ${fallbackFilename}`, "success");
}

async function loadDatasets() {
  if (!currentUser || !["admin", "analyst"].includes(currentUser.role)) return;
  const data = await request("/api/datasets");
  const isAdmin = currentUser.role === "admin";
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

async function uploadDataset() {
  if (!currentUser) {
    $("authModal").classList.remove("hidden");
    return;
  }
  const input = $("datasetFile");
  const msg = $("datasetMessage");
  if (!input.files || !input.files.length) {
    msg.className = "message error";
    msg.textContent = "请先选择要上传的 .csv 或 .xlsx 数据文件。";
    return;
  }
  const form = new FormData();
  form.append("file", input.files[0]);
  msg.className = "message";
  msg.textContent = "正在上传并校验数据集行数与列名…";
  try {
    const r = await request("/api/datasets/upload", {
      method: "POST",
      body: form,
    });
    msg.className = "message success";
    msg.textContent = `上传成功：${r.original_name}（共 ${fmt(r.row_count)} 行，列：${r.columns.join("、")}），当前状态为“${r.status}”。`;
    showToast(`数据集 ${r.original_name} 上传成功`, "success");
    input.value = "";
    await loadDatasets();
  } catch (e) {
    msg.className = "message error";
    msg.textContent = e.message;
  }
}

async function loadUsers() {
  if (!currentUser || currentUser.role !== "admin") return;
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

async function loadQuality() {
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
  $("qualityGrid").innerHTML = cells
    .map(
      ([k, v]) => `<div class="quality-item"><small>${k}</small><b>${v}</b></div>`,
    )
    .join("");
  $("qualityWarnings").innerHTML = q.warnings
    .map((w) => `<li>${esc(w)}</li>`)
    .join("");

  if ($("cockpitRowSummary")) {
    $("cockpitRowSummary").textContent =
      `销量 ${fmt(q.sales_rows)} 行 · 参数 ${fmt(q.spec_rows)} 款 · 车系 ${fmt(q.unique_vehicles)} 个`;
  }
}

async function loadVersions() {
  versionMeta = await request("/api/versions");
  if (!["baseline", "extended"].includes(activeVersion)) {
    activeVersion = "extended";
  }
  $("dataVersion").value = activeVersion;
  const latest =
    activeVersion === "extended" ? versionMeta.extended : versionMeta.baseline;
  const specExtra = Number(versionMeta.approved_specs || 0);
  $("versionHint").textContent =
    activeVersion === "extended"
      ? `当前使用：自动更新版（已入库销量至 ${latest}；汽车之家已校验入库增量配置 ${fmt(specExtra)} 款，自动与原始主表隔离存放）`
      : `当前使用：清洗主表（固定截至 ${versionMeta.baseline}，不含后续自动更新月份与新增配置快照）`;

  if ($("cockpitVersionPill")) {
    $("cockpitVersionPill").className =
      activeVersion === "extended" ? "tag blue" : "tag";
    $("cockpitVersionPill").textContent =
      activeVersion === "extended" ? `自动更新版 (${latest})` : `清洗主表 (${versionMeta.baseline})`;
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
}

async function loadUpdates() {
  if (!currentUser || currentUser.role !== "admin") return;
  const d = await request("/api/update-center/summary");
  $("scheduleEnabled").checked = Boolean(d.config.enabled);
  $("hours").value = d.config.hours;
  const running = d.runs.some((r) => r.state === "运行中");
  [
    "bothBtn",
    "verifyBtn",
    "nextBtn",
    "quickCheck",
    "captureCarBtn",
    "batchSpecsBtn",
    "syncCatalogBtn",
    "sweepBtn",
  ].forEach((id) => {
    if ($(id)) $(id).disabled = running;
  });
  if ($("stopSweepBtn")) $("stopSweepBtn").disabled = !running;
  $("scheduleHint").textContent = running
    ? "后台任务运行中…"
    : d.config.enabled
      ? `下次自动检查：${d.config.next_run || "即将执行"}`
      : "定时关闭";
  $("octoberGate").textContent = d.october
    ? `${d.october.pass ? "通过" : "失败"} · ${d.october.rows}行 / ${d.october.pages}页`
    : "未运行";
  $("mayGate").textContent = d.may
    ? `原始按车型完全一致 ${d.may.model_exact}/609 · 固化对账 ${d.may.reconciled_match}/609（100%）`
    : "未运行";
  $("sourceGate").textContent = d.gate_reason;

  const ah = d.autohome || {};
  if ($("specHeadline")) {
    $("specHeadline").textContent =
      `已入库车系 ${fmt(ah.approved_series || 0)} 个 / 新增配置 ${fmt(ah.approved_specs || 0)} 款 · 隔离 ${fmt(ah.flagged_pages || 0)} 个车系（主表 ${fmt(ah.clean_rows || 0)} 款 × ${fmt(ah.clean_cols || 0)} 列）`;
  }

  $("snapshots").innerHTML = d.snapshots.length
    ? d.snapshots
        .map((s) => {
          const note = s.check?.reason || s.note || "-";
          return `
            <tr>
              <td><b>${esc(s.month)}</b></td>
              <td>${renderStatusBadge(s.state)}</td>
              <td>${fmt(s.rows)}</td>
              <td>${esc(s.created)}</td>
              <td class="wraptext">${esc(note)}</td>
              <td>
                <a href="/api/update-center/snapshots/${s.id}?fmt=csv" target="_blank">CSV</a> /
                <a href="/api/update-center/snapshots/${s.id}?fmt=json" target="_blank">JSON</a>
              </td>
            </tr>
          `;
        })
        .join("")
    : '<tr><td colspan="6" style="text-align:center;color:var(--text-muted)">暂无月度快照</td></tr>';

  $("runLogs").innerHTML = d.runs.length
    ? d.runs
        .map(
          (r) => `
          <tr>
            <td>#${r.id}</td>
            <td>${esc(r.label || r.kind)}</td>
            <td>${esc(r.actor)}</td>
            <td>${renderStatusBadge(r.state)}</td>
            <td>${esc(r.started)}</td>
            <td>${esc(r.finished || "-")}</td>
            <td class="wraptext">${esc(r.message || "-")}</td>
          </tr>
        `,
        )
        .join("")
    : '<tr><td colspan="7" style="text-align:center;color:var(--text-muted)">暂无运行记录</td></tr>';

  clearTimeout(pollTimer);
  if (running) {
    pollTimer = setTimeout(async () => {
      await Promise.all([
        loadVersions(),
        loadUpdates(),
        loadSpecPages(specPage),
        loadHistoryCenter(),
      ]);
    }, 2500);
  }
}

async function runUpdateJob(kind, body = null) {
  $("updateMsg").className = "message";
  $("updateMsg").textContent = "已启动后台检查任务，正在刷新运行状态…";
  try {
    await request(`/api/update-center/run/${kind}`, {
      method: "POST",
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : null,
    });
    await Promise.all([loadUpdates(), loadSpecPages(specPage)]);
  } catch (e) {
    $("updateMsg").className = "message error";
    $("updateMsg").textContent = e.message;
  }
}

async function searchCarCatalog() {
  const q = $("carSearch").value.trim();
  const d = await request(
    `/api/update-center/autohome/search?q=${encodeURIComponent(q)}`,
  );
  if (!d.items.length) {
    $("carPick").innerHTML = '<option value="">未找到匹配车系</option>';
    $("carFeedback").className = "message error";
    $("carFeedback").textContent =
      "目录中未找到匹配车系，可直接输入汽车之家车系编号（如 692、5765）抓取。";
    return;
  }
  $("carPick").innerHTML = d.items
    .map(
      (x) =>
        `<option value="${esc(x.sid)}">${esc(x.name)}（编号 ${esc(x.sid)} · ${esc(x.brand || "未知品牌")}）</option>`,
    )
    .join("");
  $("carId").value = d.items[0].sid;
  $("carFeedback").className = "message";
  $("carFeedback").textContent =
    `检索到 ${d.items.length} 个候选车系，已默认选中 ${d.items[0].name}（车系编号 ${d.items[0].sid}）。`;
}

async function loadSpecPages(page = 1) {
  if (!currentUser || currentUser.role !== "admin") return;
  specPage = Math.max(1, page);
  const q = $("specFilter")?.value.trim() || "";
  const status = $("specStatus")?.value || "";
  const d = await request(
    `/api/update-center/autohome/summary?q=${encodeURIComponent(q)}&status=${encodeURIComponent(status)}&page=${specPage}&size=12`,
  );
  const totalPages = Math.max(1, Math.ceil((d.filtered || 0) / d.size));
  $("specInfo").textContent =
    `共筛选出 ${fmt(d.filtered)} 个车系快照 · 已入库新增车型 ${fmt(d.approved_specs)} 款`;
  $("specPageInfo").textContent = `第 ${d.page} / ${totalPages} 页`;
  $("prevSpec").disabled = d.page <= 1;
  $("nextSpec").disabled = d.page >= totalPages;

  $("specRows").innerHTML = d.items.length
    ? d.items
        .map(
          (r) => `
          <tr>
            <td>#${r.id}</td>
            <td><code>${esc(r.sid)}</code></td>
            <td><b>${esc(r.name)}</b></td>
            <td>${fmt(r.total)}</td>
            <td><b>${fmt(r.added)}</b></td>
            <td>${fmt(r.matched)}</td>
            <td>${fmt(r.exact)} / ${fmt(r.changed)}</td>
            <td>${renderStatusBadge(r.status)}</td>
            <td>${esc(r.ts)}</td>
            <td class="wraptext">${esc(r.note || "-")}</td>
            <td>
              <button class="tiny-action" data-view-spec="${r.id}">查看对照</button>
              <a class="tiny-action" style="text-decoration:none" href="/api/update-center/autohome/export?scope=page&page_id=${r.id}" target="_blank">CSV</a>
            </td>
          </tr>
        `,
        )
        .join("")
    : '<tr><td colspan="11" style="text-align:center;color:var(--text-muted)">暂无符合筛选条件的汽车之家车系配置快照</td></tr>';
}

async function openSpecDetail(id) {
  const d = await request(`/api/update-center/autohome/pages/${id}`);
  $("specDialogTitle").textContent =
    `${d.name}（车系编号 ${d.sid} · 快照 #${d.id} · ${d.status}）`;
  $("specDialogSub").textContent =
    `抓取时间：${d.ts} · 在售车型 ${fmt(d.total)} 款（新增 ${fmt(d.added)} 款，与主表同款 ${fmt(d.matched)} 款，异常隔离 ${fmt(d.issue || 0)} 款）· ${d.note || ""}`;

  const matchedBlocks = d.comparisons.length
    ? d.comparisons
        .map((c) => {
          const rows = c.diffs.length
            ? c.diffs
                .map(
                  (x) => `
                  <tr class="changed">
                    <td>${esc(x.column)}</td>
                    <td>${esc(x.clean)}</td>
                    <td>${esc(x.web)}</td>
                  </tr>
                `,
                )
                .join("")
            : '<tr><td colspan="3" style="color:var(--status-success)">核心可比字段与清洗主表完全一致</td></tr>';
          const samples = (c.matches || [])
            .slice(0, 6)
            .map((x) => `${esc(x.column)}=${esc(x.value)}`)
            .join("；");
          return `
            <div style="margin:12px 0;padding:12px;border:1px solid var(--border-subtle);border-radius:10px">
              <b>${esc(c.title)}</b>（specid=${esc(c.specid)} · 一致字段 ${c.same_count} 项 / 差异字段 ${c.diff_count} 项）
              <div class="hint" style="margin:4px 0 8px">一致示例：${samples || "无"}</div>
              <div class="table-wrap">
                <table>
                  <thead><tr><th>字段名</th><th>清洗主表值</th><th>汽车之家网页实采值</th></tr></thead>
                  <tbody>${rows}</tbody>
                </table>
              </div>
            </div>
          `;
        })
        .join("")
    : '<div class="message">该车系当前在售款均为 2024–2026 新增年款，清洗主表无同 specid 旧款，已在下方列出新增车型关键参数。</div>';

  const addedRows = d.added_preview.length
    ? `
      <h3 style="margin:16px 0 8px">新增在售车型预览（前 ${d.added_preview.length} 款）</h3>
      <div class="table-wrap">
        <table>
          <thead><tr><th>specid</th><th>完整车型名称</th><th>官方指导价</th><th>能源类型</th><th>上市时间</th><th>纯电续航</th><th>轴距(mm)</th><th>校验</th></tr></thead>
          <tbody>
            ${d.added_preview
              .map(
                (r) => `
                <tr>
                  <td><code>${esc(r.specid)}</code></td>
                  <td>${esc(r.车型名称)}</td>
                  <td>${esc(r.官方指导价)}</td>
                  <td>${esc(r.能源类型)}</td>
                  <td>${esc(r.上市时间)}</td>
                  <td>${esc(r.纯电续航)}</td>
                  <td>${esc(r["轴距(mm)"])}</td>
                  <td>${esc(r.校验结果 || "自动入库")}</td>
                </tr>
              `,
              )
              .join("")}
          </tbody>
        </table>
      </div>
    `
    : "";

  const issueRows = (d.issues || []).length
    ? `
      <h3 style="margin:16px 0 8px">自动隔离的异常/冲突车型（${d.issues.length} 款）</h3>
      <div class="table-wrap">
        <table>
          <thead><tr><th>specid</th><th>车型名称</th><th>官方指导价</th><th>隔离原因</th></tr></thead>
          <tbody>
            ${d.issues
              .map(
                (r) => `
                <tr class="changed">
                  <td><code>${esc(r.specid)}</code></td>
                  <td>${esc(r.title)}</td>
                  <td>${esc(r.price)}</td>
                  <td>${esc(r.reason)}</td>
                </tr>
              `,
              )
              .join("")}
          </tbody>
        </table>
      </div>
    `
    : "";

  $("specDiffBody").innerHTML = matchedBlocks + issueRows + addedRows;
  $("specDialog").showModal();
}

async function loadHistoryCenter() {
  if (!currentUser || currentUser.role !== "admin") return;
  const d = await request("/api/update-center/history");
  const c = d.catalogue || {};
  const m = d.matrix || {};
  const cl = d.clean || {};
  const sc = m.status_counts || {};
  const running = d.running;

  $("historyHeadline").textContent =
    `全目录 ${fmt(c.Clean || 0)} 车系 · 原表核验 ${fmt(m.teacher_rows || 0)} 行（U=${fmt(sc.U || 0)}） · 清洗主表 ${fmt(cl.clean_rows || 0)} 款`;
  $("runHistoryBtn").disabled = running;
  $("transferHistoryBtn").disabled = running;
  $("stopHistoryBtn").disabled = !running;
  $("historyResumeInfo").textContent = running
    ? "全目录/历史任务运行中…"
    : `断点缓存：车系页 ${fmt(d.resume?.catalog_done || 0)} 个 · 年款配置包 ${fmt(d.resume?.year_done || 0)} 份`;

  const cards = [
    ["全目录去重车系", `${fmt(c.Clean || 0)} 个（含停售 ${fmt(c.stopped_series || 0)}）`],
    ["实采成功车系", `${fmt(c.fetched_ok || 0)} 个（受限 0）`],
    ["教师原表逐车核验", `${fmt(m.teacher_rows || 0)} 行 · 未闭合 U=${fmt(sc.U || 0)}`],
    ["官网实采参数覆盖", `E=${fmt(sc.E || 0)} 完全一致 · D=${fmt(sc.D || 0)} 实采修订`],
    ["网页年款名录+历史存档", `L=${fmt(sc.L || 0)} · R=${fmt(sc.R || 0)} · B=${fmt(sc.B || 0)}`],
    ["历史参数包归档", `${fmt(d.archive?.matched_specids || 0)} 款精确命中`],
    ["清洗后主表规模", `${fmt(cl.clean_rows || 0)} 款 × ${fmt(cl.columns || 0)} 列`],
    ["主表 SHA256 前16位", (cl.sha256 || "-").slice(0, 16)],
  ];
  $("historySummaryGrid").innerHTML = cards
    .map(
      ([k, v]) =>
        `<div class="quality-item"><small>${esc(k)}</small><b>${esc(v)}</b></div>`,
    )
    .join("");

  $("historyFiles").innerHTML = (d.files || [])
    .map(
      (f) => `
      <tr>
        <td><b>${esc(f.name)}</b></td>
        <td>${fmt(Math.round((f.size || 0) / 1024))} KB</td>
        <td><code>${esc(f.sha256 || "-")}</code></td>
        <td><a href="/api/update-center/history/file/${f.index}" target="_blank">下载核验文件</a></td>
      </tr>
    `,
    )
    .join("");
}

function setAuthMode(mode) {
  authMode = mode;
  $("loginTab").classList.toggle("active", mode === "login");
  $("registerTab").classList.toggle("active", mode === "register");
  $("authTitle").textContent = mode === "login" ? "用户登录" : "注册新账号";
  $("authSubmitBtn").textContent = mode === "login" ? "立即登录" : "注册并登录";
  $("authMessage").className = "message";
  $("authMessage").textContent =
    mode === "login"
      ? "请输入已注册的用户名和密码。"
      : "首个注册账号自动成为管理员（admin），后续注册账号默认为只读访客（viewer）。";
}

async function submitAuth() {
  const username = $("authUsername").value.trim();
  const password = $("authPassword").value;
  const msg = $("authMessage");
  try {
    if (authMode === "register") {
      await request("/api/auth/register", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password }),
      });
    }
    const login = await request("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    });
    authToken = login.token;
    currentUser = login.user;
    localStorage.setItem("nev_auth_token", authToken);
    $("authPassword").value = "";
    $("authModal").classList.add("hidden");
    showToast(`欢迎回来，${currentUser.username}`, "success");
    applyRoleUI();
    await refreshRoleSections();
  } catch (e) {
    msg.className = "message error";
    msg.textContent = e.message;
  }
}

async function logout() {
  try {
    await request("/api/auth/logout", { method: "POST" });
  } catch {}
  authToken = "";
  currentUser = null;
  localStorage.removeItem("nev_auth_token");
  showToast("已安全退出登录", "info");
  applyRoleUI();
}

function initShellNavigation() {
  const shell = $("appShell");
  const collapseBtn = $("sidebarCollapseBtn");
  const mobileBtn = $("mobileNavToggle");
  const backdrop = $("sidebarBackdrop");

  if (localStorage.getItem("nev_sidebar_collapsed") === "1" && shell) {
    shell.classList.add("sidebar-collapsed");
    if (collapseBtn) collapseBtn.textContent = "⇥";
  }

  if (collapseBtn && shell) {
    collapseBtn.addEventListener("click", () => {
      const collapsed = shell.classList.toggle("sidebar-collapsed");
      collapseBtn.textContent = collapsed ? "⇥" : "⇤";
      localStorage.setItem("nev_sidebar_collapsed", collapsed ? "1" : "0");
      setTimeout(redrawCachedCharts, 220);
    });
  }

  if (mobileBtn && shell) {
    mobileBtn.addEventListener("click", () => {
      shell.classList.toggle("mobile-nav-open");
    });
  }

  if (backdrop && shell) {
    backdrop.addEventListener("click", () => {
      shell.classList.remove("mobile-nav-open");
    });
  }

  document.querySelectorAll(".sidebar .nav").forEach((link) => {
    link.addEventListener("click", () => {
      document.querySelectorAll(".sidebar .nav").forEach((n) => n.classList.remove("active"));
      link.classList.add("active");
      if ($("breadcrumbCurrent") && link.dataset.sectionTitle) {
        $("breadcrumbCurrent").textContent = link.dataset.sectionTitle;
      }
      if (shell) {
        shell.classList.remove("mobile-nav-open");
      }
    });
  });

  let resizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(redrawCachedCharts, 120);
  });
}

async function init() {
  initShellNavigation();

  const filters = await request("/api/filters");
  $("energyFilter").innerHTML = filters.energy_types
    .map(
      (t) =>
        `<option value="${esc(t)}" ${t === "新能源汽车" ? "selected" : ""}>${esc(t)}</option>`,
    )
    .join("");

  $("energyFilter").addEventListener("change", async () => {
    await refreshDashboard();
    if (currentUser && ["admin", "analyst"].includes(currentUser.role)) {
      await loadVehicles();
    }
  });

  if ($("topSearchInput")) {
    $("topSearchInput").addEventListener("input", renderTopTable);
  }

  $("dataVersion").addEventListener("change", async () => {
    activeVersion = $("dataVersion").value;
    sessionStorage.setItem("nev-version", activeVersion);
    await Promise.all([loadVersions(), refreshDashboard(), loadQuality()]);
    if (currentUser && ["admin", "analyst"].includes(currentUser.role)) {
      await Promise.all([loadVehicles(), runForecast(), runCompare()]);
    }
    showToast(
      activeVersion === "extended"
        ? "已切换至自动更新版数据集"
        : "已切换至清洗主表数据集",
      "info",
    );
  });

  $("forecastBtn").addEventListener("click", runForecast);
  $("compareBtn").addEventListener("click", runCompare);
  $("saveRunBtn").addEventListener("click", saveCurrentRun);
  $("uploadDatasetBtn").addEventListener("click", uploadDataset);

  $("exportXlsxBtn").addEventListener("click", async () => {
    const vehicle = $("compareVehicleInput").value.trim() || "Model Y";
    const horizon = Number($("compareHorizonSelect").value || 6);
    try {
      await downloadWithAuth(
        `/api/experiment/export.xlsx?vehicle=${encodeURIComponent(vehicle)}&horizon=${horizon}`,
        `experiment_${vehicle}_${horizon}m.xlsx`,
      );
    } catch (e) {
      $("compareMessage").className = "message error";
      $("compareMessage").textContent = e.message;
    }
  });

  $("exportMdBtn").addEventListener("click", async () => {
    const vehicle = $("compareVehicleInput").value.trim() || "Model Y";
    const horizon = Number($("compareHorizonSelect").value || 6);
    try {
      await downloadWithAuth(
        `/api/experiment/report.md?vehicle=${encodeURIComponent(vehicle)}&horizon=${horizon}`,
        `report_${vehicle}_${horizon}m.md`,
      );
    } catch (e) {
      $("compareMessage").className = "message error";
      $("compareMessage").textContent = e.message;
    }
  });

  $("openAuthBtn").addEventListener("click", () => {
    setAuthMode("login");
    $("authModal").classList.remove("hidden");
  });
  if ($("bannerLoginBtn")) {
    $("bannerLoginBtn").addEventListener("click", () => {
      setAuthMode("login");
      $("authModal").classList.remove("hidden");
    });
  }
  $("closeAuthBtn").addEventListener("click", () =>
    $("authModal").classList.add("hidden"),
  );
  $("authModal").addEventListener("click", (e) => {
    if (e.target === $("authModal")) {
      $("authModal").classList.add("hidden");
    }
  });
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("authModal").classList.contains("hidden")) {
      $("authModal").classList.add("hidden");
    }
  });

  $("loginTab").addEventListener("click", () => setAuthMode("login"));
  $("registerTab").addEventListener("click", () => setAuthMode("register"));
  $("authSubmitBtn").addEventListener("click", submitAuth);
  $("logoutBtn").addEventListener("click", logout);

  $("runsTable").addEventListener("click", async (e) => {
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

  $("datasetsTable").addEventListener("click", async (e) => {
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

  $("usersTable").addEventListener("click", async (e) => {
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
        msg.className = "message success";
        msg.textContent = `已将用户 ${updated.username} 的角色更新为 ${updated.role}。`;
        await loadUsers();
      } else if (toggleUid) {
        const isNowActive = e.target.getAttribute("data-active") === "1";
        const updated = await request(`/api/admin/users/${toggleUid}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ is_active: !isNowActive }),
        });
        msg.className = "message success";
        msg.textContent = `已${updated.is_active ? "启用" : "禁用"}账号 ${updated.username}。`;
        await loadUsers();
      }
    } catch (err) {
      msg.className = "message error";
      msg.textContent = err.message;
    }
  });

  $("bothBtn").addEventListener("click", () => runUpdateJob("both"));
  $("verifyBtn").addEventListener("click", () => runUpdateJob("verify"));
  $("nextBtn").addEventListener("click", () => runUpdateJob("next"));
  $("quickCheck").addEventListener("click", () => runUpdateJob("next"));
  $("saveScheduleBtn").addEventListener("click", async () => {
    try {
      await request("/api/update-center/schedule", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          enabled: $("scheduleEnabled").checked,
          hours: Number($("hours").value || 168),
        }),
      });
      $("updateMsg").className = "message success";
      $("updateMsg").textContent = "定时采集配置已保存。";
      await loadUpdates();
    } catch (e) {
      $("updateMsg").className = "message error";
      $("updateMsg").textContent = e.message;
    }
  });

  $("carBtn").addEventListener("click", searchCarCatalog);
  $("carPick").addEventListener("change", () => {
    if ($("carPick").value) $("carId").value = $("carPick").value;
  });
  $("captureCarBtn").addEventListener("click", () => {
    const raw = ($("carId").value || $("carPick").value || "").trim();
    const ids = raw
      .split(/[,，\s]+/)
      .map((s) => s.trim())
      .filter(Boolean);
    if (!ids.length) {
      $("carFeedback").className = "message error";
      $("carFeedback").textContent = "请先检索选择车系，或输入要抓取的车系编号。";
      return;
    }
    $("carFeedback").className = "message";
    $("carFeedback").textContent = `已提交车系 ${ids.join(", ")} 的参数采集任务…`;
    runUpdateJob("specs", { series_ids: ids });
  });
  $("batchSpecsBtn").addEventListener("click", () =>
    runUpdateJob("specs", { limit: 15 }),
  );
  $("syncCatalogBtn").addEventListener("click", () => runUpdateJob("catalog"));
  $("sweepBtn").addEventListener("click", () =>
    runUpdateJob("sweep", { limit: 0 }),
  );
  $("stopSweepBtn").addEventListener("click", async () => {
    await request("/api/update-center/stop-sweep", { method: "POST" });
    $("carFeedback").className = "message warning";
    $("carFeedback").textContent =
      "已发送停止信号，当前车系抓取完成后将暂停。";
    await loadUpdates();
  });
  $("specSearchBtn").addEventListener("click", () => loadSpecPages(1));
  $("prevSpec").addEventListener("click", () => loadSpecPages(specPage - 1));
  $("nextSpec").addEventListener("click", () => loadSpecPages(specPage + 1));
  $("specRows").addEventListener("click", (e) => {
    const id = e.target.getAttribute("data-view-spec");
    if (id) openSpecDetail(id);
  });
  $("closeSpecDialog").addEventListener("click", () =>
    $("specDialog").close(),
  );
  $("specDialog").addEventListener("click", (e) => {
    if (e.target === $("specDialog")) $("specDialog").close();
  });

  $("runHistoryBtn").addEventListener("click", async () => {
    $("historyFeedback").className = "message";
    $("historyFeedback").textContent =
      "已启动全目录与历史年款采集核验任务（支持断点续跑）…";
    await runUpdateJob("full", {});
    await loadHistoryCenter();
  });
  $("stopHistoryBtn").addEventListener("click", async () => {
    await request("/api/update-center/stop-sweep", { method: "POST" });
    $("historyFeedback").className = "message warning";
    $("historyFeedback").textContent =
      "已发送暂停信号，当前批次完成后将保留断点退出。";
    await loadHistoryCenter();
  });
  $("transferHistoryBtn").addEventListener("click", async () => {
    $("historyFeedback").className = "message";
    $("historyFeedback").textContent =
      "正在将在售配置快照重新投递并校验至参数中心…";
    await runUpdateJob("transfer", {});
    await Promise.all([loadHistoryCenter(), loadSpecPages(1), loadVersions()]);
  });
  $("openHistoryReportBtn").addEventListener("click", () => {
    $("reportFrame").src = "/api/update-center/history/file/-1";
    $("historyModal").showModal();
  });
  $("closeHistoryBtn").addEventListener("click", () => {
    $("historyModal").close();
    $("reportFrame").src = "about:blank";
  });
  $("historyModal").addEventListener("click", (e) => {
    if (e.target === $("historyModal")) {
      $("historyModal").close();
      $("reportFrame").src = "about:blank";
    }
  });

  await Promise.all([
    restoreSession(),
    loadVersions(),
    refreshDashboard(),
    loadQuality(),
  ]);
  await refreshRoleSections();
  if (currentUser && ["admin", "analyst"].includes(currentUser.role)) {
    await runForecast();
  }
}

init();
