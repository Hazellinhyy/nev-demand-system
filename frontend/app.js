const $ = (id) => document.getElementById(id);
let energy = "新能源汽车";
let trendData = null;
let forecastData = null;
let activeVersion = sessionStorage.getItem("nev-version") || "extended";
async function loadVersions() {
  const v = await api("/api/versions");
  const el = $("version");
  el.options[0].textContent = "清洗主表 · " + v.baseline;
  el.options[1].disabled = v.extended === v.baseline && !v.approved_specs;
  el.options[1].textContent =
    "自动更新版 · " + (el.options[1].disabled ? "暂无增量" : v.extended);
  if (el.options[1].disabled) activeVersion = "baseline";
  el.value = activeVersion;
  $("scopeText").textContent =
    activeVersion === "baseline"
      ? "按车系、厂商和生效月份核对历史动力。未能可靠识别能源的样本不计入新能源统计。"
      : "已按生效月份重新核对历史与新增销量，含 " +
        v.approved_specs +
        " 款在售增量。已应用 5 月车系修订。";
}
$("version").onchange = (e) => {
  sessionStorage.setItem("nev-version", e.target.value);
  location.reload();
};
document.querySelectorAll(".nav").forEach((a) =>
  a.addEventListener("click", () => {
    document
      .querySelectorAll(".nav")
      .forEach((b) => b.classList.toggle("active", b === a));
  }),
);
const fmt = (n) => Number(n || 0).toLocaleString("zh-CN");
let authToken = localStorage.getItem("nev_auth_token") || "";
async function api(path, options = {}) {
  const headers = {
    "X-NEV-Version": activeVersion,
    ...(options.headers || {}),
  };
  if (authToken) headers.Authorization = "Bearer " + authToken;
  const r = await fetch(path, { ...options, headers });
  if (!r.ok) {
    let j = {};
    try {
      j = await r.json();
    } catch {}
    throw new Error(j.detail || "请求失败");
  }
  return r.json();
}
function qs() {
  return "?energy_type=" + encodeURIComponent(energy);
}
function drawLine(
  canvasId,
  labels,
  values,
  forecastStart = null,
  forecastValues = null,
  validation = [],
) {
  const c = $(canvasId),
    ctx = c.getContext("2d"),
    w = c.clientWidth,
    h = c.clientHeight,
    dpr = window.devicePixelRatio || 1;
  c.width = w * dpr;
  c.height = h * dpr;
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, w, h);
  const left = 60,
    right = 22,
    top = 12,
    bottom = 30,
    iw = w - left - right,
    ih = h - top - bottom;
  const all = values.concat(forecastValues || [], validation),
    max = Math.max(1, ...all) * 1.12;
  ctx.font = "10px sans-serif";
  ctx.fillStyle = "#95a2b4";
  ctx.strokeStyle = "#edf1f6";
  ctx.lineWidth = 1;
  for (let i = 0; i <= 4; i++) {
    let y = top + (ih * i) / 4;
    ctx.beginPath();
    ctx.moveTo(left, y);
    ctx.lineTo(w - right, y);
    ctx.stroke();
    ctx.fillText(fmt(Math.round(max * (1 - i / 4))), 2, y + 3);
  }
  const x = (i) =>
    left + iw * (labels.length <= 1 ? 0 : i / (labels.length - 1));
  const y = (v) => top + ih * (1 - v / max);
  ctx.strokeStyle = "#2c70ed";
  ctx.lineWidth = 2;
  ctx.beginPath();
  values.forEach((v, i) =>
    i ? ctx.lineTo(x(i), y(v)) : ctx.moveTo(x(i), y(v)),
  );
  ctx.stroke();
  ctx.fillStyle = "#2c70ed";
  values.forEach((v, i) => {
    if (i % Math.max(1, Math.floor(values.length / 14)) === 0) {
      ctx.beginPath();
      ctx.arc(x(i), y(v), 2.5, 0, Math.PI * 2);
      ctx.fill();
    }
  });
  if (forecastValues && forecastValues.length) {
    const last = values.length - 1;
    const step = iw / Math.max(1, labels.length - 1);
    ctx.strokeStyle = "#12a88a";
    ctx.setLineDash([5, 4]);
    ctx.beginPath();
    ctx.moveTo(x(last), y(values[last]));
    forecastValues.forEach((v, i) =>
      ctx.lineTo(x(last) + (i + 1) * step, y(v)),
    );
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = "#12a88a";
    forecastValues.forEach((v, i) => {
      ctx.beginPath();
      ctx.arc(x(last) + (i + 1) * step, y(v), 3, 0, Math.PI * 2);
      ctx.fill();
    });
  }
  if (validation.length) {
    ctx.strokeStyle = "#c27d18";
    ctx.lineWidth = 2;
    ctx.setLineDash([4, 3]);
    ctx.beginPath();
    validation.forEach((v, i) => {
      const point = x(values.length - validation.length + i);
      if (!i) ctx.moveTo(point, y(v));
      else ctx.lineTo(point, y(v));
    });
    ctx.stroke();
    ctx.setLineDash([]);
  }
  const labelIdx = [
    0,
    Math.floor((labels.length - 1) / 3),
    Math.floor(((labels.length - 1) * 2) / 3),
    labels.length - 1,
  ];
  ctx.fillStyle = "#95a2b4";
  ctx.textAlign = "center";
  labelIdx.forEach((i) => {
    if (labels[i]) ctx.fillText(labels[i], x(i), h - 8);
  });
  ctx.textAlign = "left";
}
async function loadOverview() {
  const d = await api("/api/overview" + qs());
  $("totalSales").textContent = fmt(d.total_sales);
  $("vehicleCount").textContent = fmt(d.vehicle_count);
  $("makerCount").textContent = fmt(d.maker_count);
  $("latestSales").textContent = fmt(d.latest_sales);
  $("latestMonth").textContent = d.latest_month || "暂无数据";
}
async function loadTrend() {
  trendData = await api("/api/monthly" + qs());
  drawLine("trendChart", trendData.labels, trendData.values);
}
async function loadTop() {
  const d = await api("/api/top" + qs());
  $("topMonth").textContent = (d.month || "暂无月份") + " · 最新月份销量排名";
  $("topTable").innerHTML = d.items.length
    ? d.items
        .map(
          (x, i) =>
            `<tr><td>${i + 1}</td><td>${esc(x.vehicle)}</td><td>${esc(x.maker)}</td><td>${esc(x.energy_type)}</td><td>${fmt(x.sales)}</td></tr>`,
        )
        .join("")
    : '<tr><td colspan="5">当前筛选无数据</td></tr>';
}
function esc(s) {
  return String(s ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
}
async function loadEnergy() {
  const d = await api("/api/energy-distribution");
  const max = Math.max(1, ...d.sales);
  $("energyBars").innerHTML = d.labels
    .map(
      (n, i) =>
        `<div class="bar-item"><div class="bar-name" title="${esc(n)}">${esc(n)}</div><div class="bar-track"><div class="bar-fill" style="width:${(d.sales[i] / max) * 100}%"></div></div><div class="bar-value">${fmt(d.sales[i])}</div></div>`,
    )
    .join("");
}
async function loadVehicles() {
  const d = await api("/api/vehicles" + qs() + "&limit=500");
  $("vehicleOptions").innerHTML = d.items
    .map(
      (x) =>
        `<option value="${esc(x.vehicle)}">${esc(x.maker)} · ${esc(x.energy_type)}</option>`,
    )
    .join("");
}
async function loadQuality() {
  const d = await api("/api/data-quality");
  const cards = [
    ["销量记录", fmt(d.sales_rows)],
    ["数据月份", d.sales_months + "个月"],
    ["车型数量", fmt(d.sales_vehicles)],
    ["车型参数记录", fmt(d.spec_rows)],
    ["销量数据起止", d.sales_start + " 至 " + d.sales_end],
    ["能源类型可归类比例", d.energy_match_rate + "%"],
  ];
  $("qualityGrid").innerHTML = cards
    .map(
      (x) =>
        `<div class="quality-item"><small>${x[0]}</small><b>${x[1]}</b></div>`,
    )
    .join("");
  d.warnings.push(
    "同一车系、厂商、月份有多条排名的组合共 " +
      d.multi_rank_groups +
      " 组。预测结果下方可以展开查看清洗后排名和能源依据。",
  );
  $("qualityWarnings").innerHTML = d.warnings
    .map((x) => `<li>${esc(x)}</li>`)
    .join("");
}
async function refresh() {
  try {
    await Promise.all([loadOverview(), loadTrend(), loadTop(), loadVehicles()]);
  } catch (e) {
    console.error(e);
  }
}
$("energy").addEventListener("change", async (e) => {
  energy = e.target.value;
  forecastData = null;
  $("compareResult").classList.add("hidden");
  $("forecastResult").classList.add("hidden");
  await refresh();
});
$("forecastBtn").addEventListener("click", async () => {
  const v = $("vehicleSearch").value.trim(),
    h = $("horizon").value;
  if (!v) {
    $("forecastMessage").textContent = "请先输入或选择车型名称。";
    $("forecastMessage").className = "message error";
    return;
  }
  forecastData = null;
  $("forecastMessage").textContent = "正在训练模型并进行时间序列验证...";
  $("forecastMessage").className = "message";
  $("forecastResult").classList.add("hidden");
  try {
    const d = await api(
      "/api/forecast?vehicle=" +
        encodeURIComponent(v) +
        "&horizon=" +
        h +
        "&energy_type=" +
        encodeURIComponent(energy),
    );
    if (
      v !== $("vehicleSearch").value.trim() ||
      h !== $("horizon").value ||
      energy !== d.energy_type
    ) {
      $("forecastMessage").textContent = "条件已改变，请重新预测。";
      return;
    }
    forecastData = d;
    $("forecastMessage").textContent = d.mode + " · " + d.date_note;
    $("evidenceTitle").textContent =
      "查看建模依据 · " +
      d.observations.length +
      " 条榜单记录 / " +
      d.history_labels.length +
      " 个月" +
      (d.observations.length > d.history_labels.length
        ? " · 有月份包含多条排名，已合计，可能重复计量"
        : "");
    $("observationRows").innerHTML = d.observations
      .slice()
      .reverse()
      .map(
        (r) =>
          "<tr>" +
          ["月份", "排名", "厂商", "销量", "能源类别", "依据及生效月"]
            .map((k) => "<td>" + esc(r[k]) + "</td>")
            .join("") +
          "</tr>",
      )
      .join("");
    $("futureValues").innerHTML = d.forecast_labels
      .map(
        (v, i) =>
          "<div>" +
          esc(v) +
          "<b>" +
          fmt(d.forecast_values[i]) +
          " 辆</b></div>",
      )
      .join("");
    $("forecastResult").classList.remove("hidden");
    $("modelName").textContent = d.model;
    $("mae").textContent = d.metrics ? fmt(d.metrics.mae) : "—";
    $("rmse").textContent = d.metrics ? fmt(d.metrics.rmse) : "—";
    $("mape").textContent =
      d.metrics && d.metrics.mape !== null ? d.metrics.mape + "%" : "—";
    $("forecastNote").textContent =
      d.note +
      (d.metrics
        ? ` 验证集：最近${d.metrics.test_months}个月；验证模型：${d.metrics.validation_model}。`
        : " 当前样本不足以进行留出集评估。");
    const labels = d.history_labels.concat(d.forecast_labels);
    drawLine(
      "forecastChart",
      labels,
      d.history_values,
      d.forecast_labels,
      d.forecast_values,
    );
  } catch (e) {
    $("forecastMessage").textContent = e.message;
    $("forecastMessage").className = "message error";
  }
});
window.addEventListener("resize", () => {
  if (trendData) drawLine("trendChart", trendData.labels, trendData.values);
  if (forecastData)
    drawLine(
      "forecastChart",
      forecastData.history_labels.concat(forecastData.forecast_labels),
      forecastData.history_values,
      forecastData.forecast_labels,
      forecastData.forecast_values,
    );
});
(async () => {
  try {
    await loadVersions();
    const f = await api("/api/filters");
    $("energy").innerHTML = f.energy_types
      .map((x) => `<option>${esc(x)}</option>`)
      .join("");
    $("energy").value = "新能源汽车";
    energy = "新能源汽车";
    await Promise.all([refresh(), loadEnergy(), loadQuality()]);
  } catch (e) {
    $("totalSales").textContent = "加载失败";
    console.error(e);
  }
})();

// 扩展模块：登录、数据集管理、算法对比、实验导出与历史记录
(function () {
  let authMode = "login",
    currentUser = null,
    comparison = null,
    runCache = [];
  const token = () => authToken;
  const authFetch = async (url, opts = {}) => {
    const headers = { "X-NEV-Version": activeVersion, ...(opts.headers || {}) };
    if (token()) headers.Authorization = "Bearer " + token();
    const r = await fetch(url, { ...opts, headers });
    if (!r.ok) {
      let j = {};
      try {
        j = await r.json();
      } catch {}
      throw new Error(j.detail || "请求失败");
    }
    return r;
  };
  const setAuth = (data) => {
    authToken = data.token;
    localStorage.setItem("nev_auth_token", authToken);
    currentUser = data.user;
    renderAuth();
    $("authModal").classList.add("hidden");
    if (currentUser.role !== "viewer") loadDatasets();
    loadRuns();
    loadUpdateCenter(true);
  };
  function renderAuth() {
    const labels = {
      admin: "系统管理员",
      analyst: "数据分析人员",
      viewer: "普通查看用户",
    };
    $("accountName").textContent = currentUser
      ? `${currentUser.username} · ${labels[currentUser.role] || currentUser.role}`
      : "未登录";
    $("loginOpen").classList.toggle("hidden", !!currentUser);
    $("logoutBtn").classList.toggle("hidden", !currentUser);
    document.querySelectorAll("[data-roles]").forEach((el) => {
      const allowed = (el.dataset.roles || "").split(",");
      el.classList.toggle(
        "hidden",
        !currentUser || !allowed.includes(currentUser.role),
      );
    });
    $("uploadBtn").classList.toggle(
      "hidden",
      !currentUser || !["admin", "analyst"].includes(currentUser.role),
    );
    $("datasetFile").disabled =
      !currentUser || !["admin", "analyst"].includes(currentUser.role);
    if (currentUser?.role === "viewer")
      $("compareMessage").textContent =
        "普通查看用户仅可查看已发布实验结果，不能运行预测或算法对比。";
    if (currentUser?.role === "admin") {
      loadUsers();
    }
  }
  function authMessage(t, error = false) {
    $("authMessage").textContent = t;
    $("authMessage").className = "message" + (error ? " error" : "");
  }
  function setMode(mode) {
    authMode = mode;
    $("authTitle").textContent = mode === "login" ? "用户登录" : "创建账号";
    $("authSubmit").textContent = mode === "login" ? "登录" : "注册";
    $("tabLogin").classList.toggle("active", mode === "login");
    $("tabRegister").classList.toggle("active", mode === "register");
    $("authPassword").autocomplete =
      mode === "login" ? "current-password" : "new-password";
    authMessage("");
  }
  $("loginOpen").addEventListener("click", () => {
    $("authModal").classList.remove("hidden");
    setMode("login");
  });
  $("authClose").addEventListener("click", () =>
    $("authModal").classList.add("hidden"),
  );
  $("tabLogin").addEventListener("click", () => setMode("login"));
  $("tabRegister").addEventListener("click", () => setMode("register"));
  $("authSubmit").addEventListener("click", async () => {
    const username = $("authUsername").value.trim(),
      password = $("authPassword").value;
    try {
      if (authMode === "register") {
        const rr = await fetch("/api/auth/register", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ username, password }),
        });
        const jj = await rr.json();
        if (!rr.ok) throw new Error(jj.detail || "注册失败");
        setMode("login");
        authMessage(jj.message + "，请登录。");
        $("authUsername").value = username;
        return;
      }
      const r = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password }),
      });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || "登录失败");
      setAuth(j);
      $("authPassword").value = "";
    } catch (e) {
      authMessage(e.message, true);
    }
  });
  $("logoutBtn").addEventListener("click", async () => {
    try {
      await authFetch("/api/auth/logout", { method: "POST" });
    } catch {}
    authToken = "";
    localStorage.removeItem("nev_auth_token");
    currentUser = null;
    location.reload();
  });
  async function checkSession() {
    if (!authToken) {
      renderAuth();
      return;
    }
    try {
      const r = await authFetch("/api/auth/me");
      currentUser = await r.json();
      renderAuth();
      if (currentUser.role !== "viewer") loadDatasets();
      loadRuns();
      loadUpdateCenter(true);
    } catch {
      authToken = "";
      localStorage.removeItem("nev_auth_token");
      renderAuth();
    }
  }
  $("compareBtn").addEventListener("click", async () => {
    if (!currentUser) {
      $("authModal").classList.remove("hidden");
      setMode("login");
      return;
    }
    const vehicle = $("compareVehicle").value.trim(),
      horizon = $("compareHorizon").value;
    if (!vehicle) {
      $("compareMessage").textContent = "请先输入车型名称。";
      $("compareMessage").className = "message error";
      return;
    }
    comparison = null;
    $("compareMessage").textContent =
      "正在对相同时间切分训练并比较八种算法，请稍候...";
    $("compareMessage").className = "message";
    $("compareResult").classList.add("hidden");
    try {
      const r = await authFetch(
        "/api/compare?vehicle=" +
          encodeURIComponent(vehicle) +
          "&horizon=" +
          horizon +
          "&energy_type=" +
          encodeURIComponent(energy),
      );
      comparison = await r.json();
      if (
        comparison.energy_type !== energy ||
        comparison.vehicle !== $("compareVehicle").value.trim() ||
        comparison.horizon !== Number($("compareHorizon").value)
      ) {
        comparison = null;
        $("compareMessage").textContent = "条件已改变，请重新对比。";
        return;
      }
      const valid = comparison.results.filter(
        (x) => x.rmse !== null && x.status === "成功",
      );
      $("bestAlgorithm").textContent = comparison.best_by_rmse || "暂无";
      $("historyMonths").textContent = comparison.history_months + "个月";
      $("testMonths").textContent = comparison.test_months + "个月";
      $("validModels").textContent = valid.length + " / 8";
      $("compareTable").innerHTML = comparison.results
        .map(
          (x) =>
            `<tr><td>${esc(x.algorithm)}</td><td>${x.mae === null ? "—" : fmt(x.mae)}</td><td>${x.rmse === null ? "—" : fmt(x.rmse)}</td><td>${x.mape === null ? "—" : x.mape + "%"}</td><td>${x.smape === null ? "—" : x.smape + "%"}</td><td>${esc(x.status)}</td></tr>`,
        )
        .join("");
      $("compareProtocol").textContent =
        comparison.version +
        "。" +
        comparison.protocol +
        " 最优模型仅指本次留出集 RMSE 最低。蓝线为实际销量，橙色虚线为留出期回测，有外推时用绿色虚线。";
      $("compareMessage").textContent =
        comparison.mode + " · " + comparison.date_note;
      $("compareResult").classList.remove("hidden");
      const best = comparison.results.find(
        (x) => x.algorithm === comparison.best_by_rmse,
      );
      drawLine(
        "compareChart",
        comparison.history_labels.concat(comparison.forecast_labels),
        comparison.history_values,
        comparison.forecast_labels,
        best ? best.forecast : [],
        best ? best.validation_forecast : [],
      );
    } catch (e) {
      $("compareMessage").textContent = e.message;
      $("compareMessage").className = "message error";
    }
  });
  for (const id of [
    "vehicleSearch",
    "horizon",
    "compareVehicle",
    "compareHorizon",
    "energy",
  ])
    $(id).addEventListener("input", () => {
      if (id.startsWith("compare") || id === "energy") {
        comparison = null;
        $("compareResult").classList.add("hidden");
        $("compareMessage").textContent = "请按当前条件重新对比。";
      }
      if (!id.startsWith("compare")) {
        forecastData = null;
        $("forecastResult").classList.add("hidden");
        $("forecastMessage").textContent = "请按当前条件重新预测。";
      }
    });
  $("saveRunBtn").addEventListener("click", async () => {
    if (!comparison) return;
    const best = comparison.results.find(
      (x) => x.algorithm === comparison.best_by_rmse,
    );
    try {
      const r = await authFetch("/api/forecast-runs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          vehicle: comparison.vehicle,
          energy_type: energy,
          horizon: comparison.horizon,
          algorithm: comparison.best_by_rmse,
          metrics: best || {},
          comparison,
        }),
      });
      const j = await r.json();
      $("compareMessage").textContent = "实验记录已保存，编号 " + j.id;
      loadRuns();
    } catch (e) {
      $("compareMessage").textContent = e.message;
    }
  });
  async function downloadAuthed(url, name) {
    const r = await authFetch(url);
    const blob = await r.blob();
    const a = document.createElement("a");
    const u = URL.createObjectURL(blob);
    a.href = u;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(u);
  }
  $("exportXlsxBtn").addEventListener("click", async () => {
    if (!comparison) return;
    try {
      await downloadAuthed(
        "/api/experiment/export.xlsx?vehicle=" +
          encodeURIComponent(comparison.vehicle) +
          "&horizon=" +
          comparison.horizon +
          "&energy_type=" +
          encodeURIComponent(energy),
        "新能源汽车算法对比实验.xlsx",
      );
    } catch (e) {
      $("compareMessage").textContent = e.message;
    }
  });
  $("exportMdBtn").addEventListener("click", async () => {
    if (!comparison) return;
    try {
      await downloadAuthed(
        "/api/experiment/report.md?vehicle=" +
          encodeURIComponent(comparison.vehicle) +
          "&horizon=" +
          comparison.horizon +
          "&energy_type=" +
          encodeURIComponent(energy),
        "新能源汽车论文实验报告.md",
      );
    } catch (e) {
      $("compareMessage").textContent = e.message;
    }
  });
  $("uploadBtn").addEventListener("click", async () => {
    if (!currentUser) {
      $("authModal").classList.remove("hidden");
      return;
    }
    const f = $("datasetFile").files[0];
    if (!f) {
      $("datasetMessage").textContent = "请先选择 CSV 或 Excel 文件。";
      return;
    }
    const fd = new FormData();
    fd.append("file", f);
    $("datasetMessage").textContent = "正在上传并检查文件格式...";
    try {
      const r = await authFetch("/api/datasets/upload", {
        method: "POST",
        body: fd,
      });
      const j = await r.json();
      $("datasetMessage").textContent =
        `上传成功：${j.filename}，读取 ${j.rows ?? "未知"} 条记录。文件进入待校验区，尚未替换当前数据源。`;
      loadDatasets();
    } catch (e) {
      $("datasetMessage").textContent = e.message;
      $("datasetMessage").className = "message error";
    }
  });
  window.deleteDataset = async (id) => {
    if (!confirm("确定删除该上传文件吗？此操作不可恢复。")) return;
    try {
      await authFetch("/api/datasets/" + id, { method: "DELETE" });
      loadDatasets();
    } catch (e) {
      $("datasetMessage").textContent = e.message;
    }
  };
  async function loadDatasets() {
    if (!currentUser) return;
    try {
      const r = await authFetch("/api/datasets");
      const d = await r.json();
      $("activeSources").textContent =
        "当前生效数据源：" + d.active_sources.join("、") + "。" + d.note;
      $("datasetTable").innerHTML = d.items.length
        ? d.items
            .map(
              (x) =>
                `<tr><td>${esc(x.original_name)}</td><td>${esc(x.file_type)}</td><td>${fmt(x.row_count || 0)}</td><td>${(x.size_bytes / 1024 / 1024).toFixed(2)} MB</td><td>${esc(x.uploaded_at.slice(0, 16).replace("T", " "))}</td><td>${esc(x.status)}</td><td>${currentUser.role === "admin" ? `${x.status === "待审核" ? `<button class="tiny-action" onclick="reviewDataset(${x.id},'approve')">通过</button><button class="tiny-action" onclick="reviewDataset(${x.id},'reject')">驳回</button>` : ""}<button class="tiny-danger" onclick="deleteDataset(${x.id})">删除</button>` : "—"}</td></tr>`,
            )
            .join("")
        : '<tr><td colspan="7">暂无可查看数据集</td></tr>';
    } catch (e) {
      $("datasetMessage").textContent = e.message;
    }
  }
  window.reviewDataset = async (id, decision) => {
    try {
      const r = await authFetch("/api/admin/datasets/" + id + "/review", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ decision }),
      });
      const j = await r.json();
      $("datasetMessage").textContent = "审核结果：" + j.status + "。" + j.note;
      loadDatasets();
    } catch (e) {
      $("datasetMessage").textContent = e.message;
    }
  };
  async function loadRuns() {
    if (!currentUser) return;
    try {
      const r = await authFetch("/api/forecast-runs");
      const d = await r.json();
      runCache = d.items;
      $("runsTable").innerHTML = d.items.length
        ? d.items
            .map(
              (x) =>
                `<tr><td>${esc(x.created_at.slice(0, 16).replace("T", " "))}</td><td>${esc(x.username || "")}</td><td>${esc(x.vehicle)}</td><td>${esc(x.energy_type || "—")}</td><td>${x.result?.stale ? "历史回测" : x.horizon + "个月"}</td><td>${esc(x.algorithm)}</td><td>${fmt(x.metrics.mae)}</td><td>${fmt(x.metrics.rmse)}</td><td><button class="tiny-action" onclick="viewRun(${x.id})">查看结果</button></td><td>${currentUser.role === "admin" ? `<button class="tiny-action" onclick="publishRun(${x.id},${x.status !== "published"})">${x.status === "published" ? "取消发布" : "发布"}</button>` : esc(x.status === "published" ? "已发布" : "个人记录")}</td></tr>`,
            )
            .join("")
        : '<tr><td colspan="10">暂无可查看实验记录</td></tr>';
    } catch (e) {
      console.warn(e);
    }
  }
  window.viewRun = (id) => {
    const x = runCache.find((v) => v.id === id);
    if (!x) return;
    const comp = x.result?.comparison || {};
    const best = (comp.results || []).find((v) => v.algorithm === x.algorithm);
    const labels = comp.forecast_labels || [];
    const vals = best?.forecast || [];
    $("runDetail").classList.remove("hidden");
    $("runDetail").innerHTML =
      `<b>${esc(x.vehicle)} · ${esc(x.algorithm)}</b><br>数据版本 ${esc(x.result?.version || "历史记录")}　发布状态 ${x.status === "published" ? "已发布" : "未发布"}<br>${esc(x.result?.date_note || "")}<br>样本外推　${labels.length ? labels.map((m, i) => `${esc(m)}：${fmt(vals[i] ?? 0)} 辆`).join("；") : "无外推数据。"}`;
  };
  window.publishRun = async (id, published) => {
    try {
      await authFetch("/api/admin/forecast-runs/" + id + "/publish", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ published }),
      });
      loadRuns();
    } catch (e) {
      alert(e.message);
    }
  };
  async function loadUsers() {
    if (!currentUser || currentUser.role !== "admin") return;
    try {
      const r = await authFetch("/api/admin/users");
      const d = await r.json();
      const roleName = {
        admin: "系统管理员",
        analyst: "数据分析人员",
        viewer: "普通查看用户",
      };
      $("usersTable").innerHTML = d.items
        .map(
          (u) =>
            `<tr><td>${esc(u.username)}</td><td><select id="role-${u.id}"><option value="admin" ${u.role === "admin" ? "selected" : ""}>系统管理员</option><option value="analyst" ${u.role === "analyst" ? "selected" : ""}>数据分析人员</option><option value="viewer" ${u.role === "viewer" ? "selected" : ""}>普通查看用户</option></select></td><td>${u.is_active ? "启用" : "停用"}</td><td>${esc(u.created_at.slice(0, 16).replace("T", " "))}</td><td><button class="tiny-action" onclick="saveUser(${u.id})">保存角色</button><button class="tiny-danger" onclick="toggleUser(${u.id},${u.is_active ? 0 : 1})">${u.is_active ? "停用" : "启用"}</button></td></tr>`,
        )
        .join("");
    } catch (e) {
      $("usersMessage").textContent = e.message;
    }
  }
  window.saveUser = async (id) => {
    try {
      const role = $("role-" + id).value;
      await authFetch("/api/admin/users/" + id, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ role }),
      });
      $("usersMessage").textContent = "用户角色已更新。";
      loadUsers();
    } catch (e) {
      $("usersMessage").textContent = e.message;
    }
  };
  window.toggleUser = async (id, is_active) => {
    try {
      await authFetch("/api/admin/users/" + id, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ is_active }),
      });
      $("usersMessage").textContent = "账号状态已更新。";
      loadUsers();
    } catch (e) {
      $("usersMessage").textContent = e.message;
    }
  };
  $("refreshRunsBtn").addEventListener("click", loadRuns);
  $("refreshUsersBtn")?.addEventListener("click", loadUsers);

  const U = "/api/update-center";
  let timer = null,
    previousUpdate = "";
  function updateMsg(text, error = false) {
    $("updateMessage").textContent = text;
    $("updateMessage").className = error ? "message error" : "message";
  }
  const ts = (t) => (t ? t.slice(0, 19).replace("T", " ") : "—");
  async function loadUpdateCenter(reset = false) {
    clearTimeout(timer);
    if (currentUser?.role !== "admin") return;
    try {
      const data = await api(U + "/summary"),
        g = data.gate,
        cfg = data.config;

      renderSpecs(data.parameters, data.busy);
      $("historyRun").disabled = $("historyTransfer").disabled = data.busy;
      if (!data.busy || !$("historyCards").children.length)
        renderHistory().catch(
          (e) => ($("historyNote").textContent = e.message),
        );
      $("stopSweep").hidden = !(
        data.busy && ["sweep", "full"].includes(data.jobs[0]?.kind)
      );
      const cards = [
        [
          "10 月完整性",
          data.items.find((x) => x.id === cfg.october)?.count + " / 629",
        ],
        ["5 月按排名销量相同", g.sales_equal + " / 609"],
        ["按车型、厂商和销量匹配", g.model_equal + " / 609"],
        ["按原排名七列一致", g.all_equal + " / 609"],
      ];
      $("auditCards").innerHTML = cards
        .map(
          ([k, v]) =>
            '<div class="quality-item"><small>' +
            esc(k) +
            "</small><b>" +
            esc(v) +
            "</b></div>",
        )
        .join("");
      $("sourceGate").textContent = g.exact_pass
        ? "销量表七列一致"
        : "销量表有字段差异";
      $("auditText").textContent =
        (g.sales_pass
          ? "两个整月均采集完整。"
          : "整月校验未通过，保留上次有效数据。") +
        "5 月按排名核对，年月、排名、车型、厂商、销量五项一致 " +
        g.core_equal +
        " 行，售价差异 " +
        g.price_diff +
        " 行。上述为原始对照。交付版已校正 5 月并列组，ID.7、比亚迪e2 各 1 辆。历史报价保留。";
      if (reset === true) {
        $("scheduled").checked = !!cfg.enabled;
        $("hours").value = cfg.hours;
      }
      const latest = data.items.find((x) => x.complete && x.state === "已入库");
      const next = data.items.find((x) => x.month === data.next_capture);
      const ended = data.next_capture >= data.current;
      $("freshness").textContent =
        "已获取至 " +
        (latest?.month || data.versions.baseline) +
        "　·　" +
        (ended
          ? "最近已结束月份均已获取"
          : "下一期 " +
            data.next_capture +
            (next?.state === "暂无数据" ? " 暂无数据" : " 待检查")) +
        "　·　自动入库至 " +
        data.versions.extended;
      $("nextBtn").textContent = data.busy ? "正在检查…" : "一键更新两张表";
      $("quickCheck").disabled = $("nextBtn").disabled = data.busy;
      $("quickCheck").textContent = $("nextBtn").textContent;
      $("salesOnly").disabled = data.busy || ended;
      $("verifyBtn").disabled = data.busy;
      $("scheduleNote").textContent =
        "按月补采销量，遇到空榜仍会检查 8 个车系的在售参数。定时检查需要保持服务运行。" +
        (cfg.enabled
          ? "下次检查时间 " +
            new Date(cfg.next_run * 1000).toLocaleString("zh-CN")
          : "定时采集已关闭。");
      $("snapshots").innerHTML = data.items
        .map((s) => {
          return (
            "<tr><td>" +
            esc(s.month) +
            "</td><td>" +
            s.count +
            " / " +
            s.pages +
            "</td><td>" +
            (s.complete
              ? fmt(s.sales)
              : s.state === "暂无数据"
                ? "—"
                : "未完整") +
            "</td><td>" +
            esc(s.state) +
            "</td><td>" +
            esc(ts(s.observed)) +
            "<br>" +
            esc(s.origin) +
            '</td><td><button class="tiny-action" onclick="getSnap(' +
            s.id +
            ',0)">CSV</button><button class="tiny-action" onclick="getSnap(' +
            s.id +
            ',1)">日志</button></td><td class="wraptext">' +
            esc(s.note ? s.reviewer + " · " + s.note : s.error || "") +
            "</td></tr>"
          );
        })
        .join("");
      $("jobTable").innerHTML =
        data.jobs
          .map(
            (j) =>
              "<tr><td>" +
              esc(ts(j.started)) +
              "</td><td>" +
              esc(j.actor) +
              "</td><td>" +
              ({
                verify: "双月复核",
                both: "双表更新",
                next: "补采销量",
                catalog: "车系目录",
                specs: "车型参数",
                sweep: "在售补采",
                full: "全目录及年款",
                transfer: "在售配置复核",
              }[j.kind] || "其他") +
              "</td><td>" +
              esc(j.state) +
              '</td><td class="wraptext">' +
              esc(j.message) +
              "</td></tr>",
          )
          .join("") ||
        '<tr><td colspan="5">本机尚未发起任务。随包快照的时间与分页记录可在上表下载。</td></tr>';
      const revision = JSON.stringify(data.versions);
      if (previousUpdate && revision !== previousUpdate && !data.busy) {
        await loadVersions();
        if (activeVersion === "extended") {
          forecastData = null;
          comparison = null;
          $("forecastResult").classList.add("hidden");
          $("compareResult").classList.add("hidden");
          $("forecastMessage").textContent = $("compareMessage").textContent =
            "数据已更新，请按最新样本重新运行。";
          await Promise.all([refresh(), loadEnergy(), loadQuality()]);
        }
      }
      if (!data.busy) previousUpdate = revision;
      if (data.busy) {
        updateMsg(data.jobs[0]?.message || "任务进行中");
        timer = setTimeout(() => loadUpdateCenter(), 3000);
      } else if (
        data.jobs.length &&
        (reset === true || $("updateMessage").dataset.run)
      ) {
        delete $("updateMessage").dataset.run;
        updateMsg(data.jobs[0].message, /失败|隔离/.test(data.jobs[0].state));
      }
    } catch (e) {
      updateMsg(e.message, true);
    }
  }
  const protect =
    (fn) =>
    async (...args) => {
      try {
        await fn(...args);
      } catch (e) {
        updateMsg(e.message, true);
      }
    };
  const write = (path, body) =>
    api(U + path, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  window.getSnap = protect((id, meta) =>
    downloadAuthed(
      U + "/snapshots/" + id + (meta ? "?fmt=json" : ""),
      "快照_" + id + (meta ? ".json" : ".csv"),
    ),
  );
  $("scheduleBtn").onclick = protect(async () => {
    await write("/schedule", {
      enabled: $("scheduled").checked,
      hours: Number($("hours").value),
    });
    await loadUpdateCenter(true);
    updateMsg("定时设置已保存。");
  });
  $("refreshUpdates").onclick = () => loadUpdateCenter(true);
  $("exportHistory").onclick = protect(() =>
    downloadAuthed(U + "/history.csv", "2015年以来月度销量.csv"),
  );
  $("exportNev").onclick = protect(() =>
    downloadAuthed(U + "/nev-history.csv", "新能源预测样本_七列.csv"),
  );
  $("exportGroups").onclick = protect(() =>
    downloadAuthed(U + "/historical-groups.csv", "53组核验明细.csv"),
  );
  $("exportHigh").onclick = protect(() =>
    downloadAuthed(U + "/high-sales.csv", "45条高值核验.csv"),
  );
  $("exportSix").onclick = protect(() =>
    downloadAuthed(U + "/six-models.csv", "六车型逐月核验.csv"),
  );
  $("exportAudited").onclick = protect(() =>
    downloadAuthed(U + "/audited-sales.csv", "全部销量复核明细.csv"),
  );
  $("rankDiff").onclick = protect(() =>
    downloadAuthed(U + "/compare.csv", "5月逐排名对照.csv"),
  );
  $("releaseDiff").onclick = protect(() =>
    downloadAuthed(U + "/compare.csv?mode=release", "五月84条逐行核验.csv"),
  );
  $("modelDiff").onclick = protect(() =>
    downloadAuthed(U + "/compare.csv?mode=model", "5月逐车型对照.csv"),
  );
  function launchJob(kind) {
    return protect(async () => {
      $("nextBtn").disabled = true;
      $("quickCheck").disabled = true;
      $("verifyBtn").disabled = true;
      try {
        await api(U + "/run/" + kind, { method: "POST" });
      } catch (e) {
        await loadUpdateCenter();
        throw e;
      }
      $("updateMessage").dataset.run = "1";
      updateMsg("正在启动 Playwright，进度每 3 秒更新。");
      await loadUpdateCenter();
    });
  }
  $("verifyBtn").onclick = launchJob("verify");
  const AH = U + "/autohome";
  let specData,
    carPage = 0;

  function renderSpecs(s, busy) {
    specData = s;

    $("specCards").innerHTML = [
      ["有快照车系 / 目录总数", fmt(s.checked) + " / " + fmt(s.catalog)],
      ["在售快照配置", fmt(s.rows)],
      ["已隔离配置", fmt(s.issues)],
      ["已入库增量配置", fmt(s.active)],
    ]
      .map(
        ([t, v]) =>
          '<div class="quality-item"><small>' +
          t +
          "</small><b>" +
          v +
          "</b></div>",
      )
      .join("");
    $("specInfo").textContent =
      "目录最近同步于 " +
      ts(s.last_catalog) +
      "（北京时间），含停售等车系。" +
      fmt(s.priced) +
      " 个车系有万元报价。每批优先补查销量榜中尚未采集的车系，导出采用原表 " +
      fmt(s.columns) +
      " 列。";
    $("carFailures").hidden = !s.errors.length;
    $("carIssues").innerHTML = s.errors
      .map(
        (x) =>
          "<p>" +
          esc(x.name) +
          "（" +
          esc(x.sid) +
          "）" +
          " · " +
          esc(ts(x.checked)) +
          " · " +
          esc(x.problem) +
          "</p>",
      )
      .join("");
    for (const id of ["fetchCar", "rotateCars", "sweepCars", "catalogCars"])
      $(id).disabled = busy;
    drawSpecs();
  }
  function drawSpecs() {
    if (!specData) return;
    const word = $("specFilter").value.trim().toLowerCase().replace(/\s/g, ""),
      st = $("specStatus").value;
    const list = specData.items.filter(
      (x) =>
        (!st || x.status === st) &&
        (x.name.toLowerCase().replace(/\s/g, "").includes(word) ||
          x.sid.includes(word)),
    );
    const pages = Math.max(1, Math.ceil(list.length / 10));
    carPage = Math.min(Math.max(0, carPage), pages - 1);
    $("specRows").innerHTML =
      list
        .slice(carPage * 10, carPage * 10 + 10)
        .map(
          (x) =>
            "<tr><td>" +
            esc(x.name) +
            " · " +
            esc(x.sid) +
            "</td><td>" +
            x.n +
            "</td><td>" +
            x.added +
            "</td><td>" +
            x.matched +
            "</td><td>" +
            x.issue +
            "</td><td>" +
            esc(ts(x.checked || x.ts)) +
            (x.problem ? " · 异常" : "") +
            "</td><td>" +
            esc(x.status) +
            '</td><td><button class="tiny-action" onclick="showCar(' +
            x.id +
            ')">对照</button><button class="tiny-action" onclick="getCar(' +
            x.id +
            ')">CSV</button></td></tr>',
        )
        .join("") || '<tr><td colspan="8">尚无符合条件的采集记录。</td></tr>';
    $("carCount").textContent =
      "第 " +
      (carPage + 1) +
      " / " +
      pages +
      " 页 · 共 " +
      list.length +
      " 个车系";
    $("carPrev").disabled = carPage === 0;
    $("carNext").disabled = carPage === pages - 1;
  }
  $("carPrev").onclick = () => {
    carPage--;
    drawSpecs();
  };
  $("carNext").onclick = () => {
    carPage++;
    drawSpecs();
  };
  for (const id of ["specFilter", "specStatus"])
    $(id).oninput = () => {
      carPage = 0;

      drawSpecs();
    };
  window.getCar = protect((id) =>
    downloadAuthed(
      AH + "/export?scope=page&idx=" + id,
      "车系快照_" + id + ".csv",
    ),
  );
  $("exportCars").onclick = protect(() =>
    downloadAuthed(
      AH + "/export?scope=validated",
      "汽车之家_全部已入库配置.csv",
    ),
  );
  $("downloadCars").onclick = protect(() =>
    downloadAuthed(AH + "/export?scope=captured", "汽车之家_在售配置.csv"),
  );
  window.showCar = protect(async (id) => {
    const d = await api(AH + "/pages/" + id),
      s = specData.items.find((x) => x.id === id);
    $("detailTitle").textContent = s.name + " · " + d.items.length + " 款";
    $("specDetail").innerHTML =
      '<p class="hint">' +
      esc(ts(d.at)) +
      " · " +
      esc(s.actor) +
      " · " +
      esc(d.status) +
      ' · <a target="_blank" rel="noopener" href="' +
      esc(d.url) +
      '">查看参数来源 ↗</a></p><p class="hint">' +
      esc(s.note ? s.reviewer + " · " + ts(s.reviewed) + " · " + s.note : "") +
      "</p>" +
      d.items
        .map((i) => {
          let r = i.result,
            rows = r.fields.length
              ? r.fields
              : Object.entries(i.fields).map(([k, v]) => [k, "", v, "网页"]);
          rows = [
            ...rows,
            ...Object.entries(i.extra).map(([k, v]) => [k, "", v, "另存"]),
          ];
          return (
            "<details><summary>" +
            esc(r.name) +
            " · " +
            esc(r.status) +
            (r.line
              ? " · 主表第 " +
                r.line +
                " 行 · " +
                r.equal +
                " 项一致 / " +
                r.diff +
                " 项不同"
              : " · 有效值 " + r.useful + " 项") +
            '</summary><div class="table-wrap"><table><thead><tr><th>字段</th><th>主表</th><th>网页</th><th>状态</th></tr></thead><tbody>' +
            rows
              .map(
                (t) =>
                  '<tr class="' +
                  (t[3] === "不同" ? "changed" : "") +
                  '">' +
                  t.map((v) => "<td>" + esc(v) + "</td>").join("") +
                  "</tr>",
              )
              .join("") +
            "</tbody></table></div></details>"
          );
        })
        .join("");
    $("specDialog").showModal();
  });
  $("detailClose").onclick = () => $("specDialog").close();
  $("carSearch").oninput = () => {
    $("carId").innerHTML = "";
    $("carFeedback").textContent = "请查询目录并选择对应车系。";
  };
  $("findCar").onclick = protect(async () => {
    const word = $("carSearch").value.trim();
    if (!word) return;
    const rows = await api(AH + "/search?q=" + encodeURIComponent(word));
    if (word !== $("carSearch").value.trim()) return;
    $("carId").replaceChildren(
      ...rows.map(
        (r) =>
          new Option(
            r.name + " · " + r.sid + " " + (r.price || "未列报价"),
            r.sid,
          ),
      ),
    );
    $("carFeedback").textContent = rows.length
      ? "请核对所选车系后再更新。"
      : "未查到对应车系，可同步目录后再试。";
  });
  $("carSearch").onkeydown = (e) => {
    if (e.key === "Enter") $("findCar").click();
  };
  $("fetchCar").onclick = () => {
    const id = $("carId").value;
    if (!id) {
      $("carFeedback").textContent = "请先查询目录并选择车系。";
      return;
    }
    $("carFeedback").textContent = "已请求检查所选车系，进度见上方任务区。";
    $("specFilter").value = id;
    $("specFilter").dispatchEvent(new Event("input"));
    $("specStatus").value = "";
    launchJob("specs?sid=" + encodeURIComponent(id))();
  };
  $("sweepCars").onclick = () => {
    if (
      confirm(
        "将依次检查近 24 小时未尝试的候选车系，当前约 " +
          fmt(specData.sweep_count) +
          " 个。范围为带万元报价或出现在最新销量榜的车系。可能耗时数小时，可随时停止并保留进度。继续吗？",
      )
    )
      launchJob("sweep")();
  };
  $("stopSweep").onclick = protect(async () => {
    const r = await api(U + "/stop-sweep", { method: "POST" });
    updateMsg(r.message);
  });
  const HROOT = U + "/history";
  let reportUrl;
  async function renderHistory() {
    let h = await api(HROOT),
      d = h.data,
      c = h.baseline;
    $("historyCards").innerHTML = [
      ["清洗基线配置", fmt(c.rows)],
      ["修正有效值", fmt(c.metrics.edited)],
      ["网页参数配置", fmt(d.configs)],
      ["目录配置编号", fmt(d.directory_ids)],
    ]
      .map(
        ([k, v]) =>
          '<div class="quality-item"><small>' +
          k +
          "</small><b>" +
          v +
          "</b></div>",
      )
      .join("");
    $("historyNote").textContent =
      "主表保留教师 1,689 列。按配置编号合并，单一来源单独标注。无法确认的冲突字段留空。" +
      (h.bundled ? "随包核验" : "本机最新核验") +
      "于 " +
      ts(d.computed) +
      " 完成，共尝试 " +
      fmt(d.series) +
      " 个车系。" +
      fmt(d.coverage["网页参数"]) +
      " 行有唯一网页参数，" +
      fmt(d.coverage["历史包"]) +
      " 行采用历史存档。未取得全部编号的详细参数。";
    $("historyRun").textContent = h.resume
      ? "继续全目录及历史年款更新"
      : "全目录及历史年款更新";
    const old = $("historyFiles").value;
    $("historyFiles").replaceChildren(
      ...h.files.map((v, i) => new Option(v, String(i))),
    );
    if (old) $("historyFiles").value = old;
  }
  $("historyTransfer").onclick = launchJob("transfer");
  $("historyRun").onclick = () => {
    if (
      confirm(
        "将读取公开品牌、停售目录及各年款参数，可能持续数小时，占用数 GB 空间。可停止并续跑。请确认网站允许相应访问。继续吗？",
      )
    )
      launchJob("full")();
  };
  $("historyExport").onclick = protect(() =>
    downloadAuthed(
      HROOT + "/file/" + $("historyFiles").value,
      $("historyFiles").selectedOptions[0].text,
    ),
  );
  $("getClean").onclick = protect(() =>
    downloadAuthed(HROOT + "/clean", "汽车之家_清洗主表.csv"),
  );
  $("showHistory").onclick = protect(async () => {
    const r = await authFetch(HROOT + "/file/-1");
    reportUrl = URL.createObjectURL(
      new Blob([await r.arrayBuffer()], { type: "text/html;charset=utf-8" }),
    );
    $("reportFrame").src = reportUrl;
    $("historyModal").showModal();
  });
  $("closeHistory").onclick = () => $("historyModal").close();
  $("historyModal").onclose = () => {
    $("reportFrame").src = "about:blank";
    if (reportUrl) URL.revokeObjectURL(reportUrl);
  };
  $("rotateCars").onclick = launchJob("specs");
  $("catalogCars").onclick = launchJob("catalog");

  $("nextBtn").onclick = launchJob("both");
  $("salesOnly").onclick = launchJob("next");
  $("quickCheck").onclick = () => {
    document.querySelector('[href="#updates"]').click();
    $("nextBtn").click();
  };
  checkSession();
})();
