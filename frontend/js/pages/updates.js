import { $, esc, fmt, renderStatusBadge, showToast } from "../components/dom.js";
import { downloadWithAuth, request } from "../api/client.js";
import { renderVersions } from "./dashboard.js";
import { hasRole } from "../auth/session.js";

let pollTimer = null;
let specPage = 1;
let updatesInitialized = false;
let pollRefreshHook = null;

export function getSpecPage() {
  return specPage;
}

export function setPollRefreshHook(hook) {
  pollRefreshHook = hook;
}

function formatBytesToMB(bytes) {
  const n = Number(bytes || 0);
  if (!n) return "0 MB";
  if (n >= 1024 * 1024 * 1024) {
    return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  }
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
}

export async function loadSystemStatus() {
  if (!hasRole("admin") || !$("systemStatusGrid")) return;
  try {
    const s = await request("/api/update-center/system-status");
    const lastTask = s.recent_tasks && s.recent_tasks[0];
    const lastErr = s.recent_errors && s.recent_errors[0];
    const cells = [
      ["API 与数据库状态", `${s.api_health === "ok" ? "运行正常" : "降级"} · SQLite ${s.sqlite_version}`],
      ["数据库 Schema 与体积", `迁移版本 v${s.schema_version || "-"} · ${formatBytesToMB(s.db_file_size_bytes)}`],
      ["磁盘可用与备份状态", `可用 ${s.disk_free_bytes ? formatBytesToMB(s.disk_free_bytes) : "未采集"} · 备份 ${fmt(s.backup_count)} 份`],
      ["单进程任务锁状态", s.busy ? "锁定中（有后台任务运行）" : "空闲（可发起新任务）"],
      ["当前激活数据版本", s.active_data_version || "-"],
      [
        "最近一次任务结果",
        lastTask
          ? `#${lastTask.id} ${lastTask.label || lastTask.kind} (${lastTask.state})`
          : "暂无任务记录",
      ],
      [
        "最近异常/隔离记录",
        lastErr
          ? `#${lastErr.id} ${lastErr.state}：${String(lastErr.error_detail || lastErr.message || "").slice(0, 38)}`
          : "无异常记录",
      ],
      [
        "定时调度状态",
        s.scheduler?.enabled
          ? `已启用（每 ${s.scheduler.hours} 小时 · 下次 ${s.scheduler.next_run_iso || "待定"}）`
          : "未开启定时自动检查",
      ],
    ];
    $("systemStatusGrid").innerHTML = cells
      .map(
        ([k, v]) => `<div class="quality-item"><small>${esc(k)}</small><b>${esc(v)}</b></div>`,
      )
      .join("");
  } catch (err) {
    console.error("[NEV] 加载系统监控状态失败:", err);
  }
}

export async function loadUpdates() {
  if (!hasRole("admin")) return;
  const d = await request("/api/update-center/summary");
  if (d.versions) renderVersions(d.versions);
  const runs = d.runs || d.jobs || [];
  const snapshots = d.snapshots || d.items || [];

  if ($("scheduleEnabled")) {
    $("scheduleEnabled").checked = Boolean(d.config?.enabled);
  }
  if ($("hours") && d.config?.hours) {
    $("hours").value = d.config.hours;
  }
  const running = Boolean(d.busy) || runs.some((r) => r.state === "运行中");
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
  if ($("scheduleHint")) {
    const nextIso = d.config?.next_run_iso || d.config?.next_run || "即将执行";
    const lastState = d.config?.last_task_state
      ? ` · 最近结果：${d.config.last_task_state}`
      : "";
    $("scheduleHint").textContent = running
      ? "后台任务运行中…"
      : d.config?.enabled
        ? `下次自动检查：${nextIso}${lastState}`
        : `定时关闭${lastState}`;
  }
  if ($("octoberGate")) {
    $("octoberGate").textContent = d.october
      ? `${d.october.pass ? "通过" : "失败"} · ${d.october.rows}行 / ${d.october.pages}页`
      : "未运行";
  }
  if ($("mayGate")) {
    $("mayGate").textContent = d.may
      ? `原始按车型完全一致 ${d.may.model_exact}/609 · 固化对账 ${d.may.reconciled_match}/609（100%）`
      : "未运行";
  }
  if ($("sourceGate")) {
    $("sourceGate").textContent = d.gate_reason || d.gate?.reason || "-";
  }

  const ah = d.autohome || {};
  if ($("specHeadline")) {
    $("specHeadline").textContent =
      `已入库车系 ${fmt(ah.approved_series || 0)} 个 / 新增配置 ${fmt(ah.approved_specs || 0)} 款 · 隔离 ${fmt(ah.flagged_pages || 0)} 个车系（主表 ${fmt(ah.clean_rows || 0)} 款 × ${fmt(ah.clean_cols || 0)} 列）`;
  }

  if ($("snapshots")) {
    $("snapshots").innerHTML = snapshots.length
      ? snapshots
          .map((s) => {
            const note = s.check?.reason || s.note || "-";
            const rowCount = s.rows ?? s.count ?? 0;
            return `
              <tr>
                <td><b>${esc(s.month)}</b></td>
                <td>${renderStatusBadge(s.state)}</td>
                <td>${fmt(rowCount)}</td>
                <td>${esc(s.created)}</td>
                <td class="wraptext">${esc(note)}</td>
                <td>
                  <button class="tiny-action" type="button" data-update-file="snapshots/${s.id}?fmt=csv" data-name="${esc(s.month)}.csv">CSV</button>
                  <button class="tiny-action" type="button" data-update-file="snapshots/${s.id}?fmt=json" data-name="${esc(s.month)}.json">JSON</button>
                </td>
              </tr>
            `;
          })
          .join("")
      : '<tr><td colspan="6" style="text-align:center;color:var(--text-muted)">暂无月度快照</td></tr>';
  }

  if ($("runLogs")) {
    $("runLogs").innerHTML = runs.length
      ? runs
          .map((r) => {
            const ops = [
              `<button class="tiny-action" data-task-detail="${r.id}">详情</button>`,
            ];
            if (r.can_resume && !running) {
              ops.push(
                `<button class="tiny-action" data-task-retry="${r.id}">续跑</button>`,
              );
            } else if (r.can_retry && !running) {
              ops.push(
                `<button class="tiny-action" data-task-retry="${r.id}">重试</button>`,
              );
            }
            return `
            <tr>
              <td>#${r.id}</td>
              <td><b>${esc(r.label || r.kind)}</b></td>
              <td><small>${esc(r.source || "公开网页数据源")}</small></td>
              <td>${esc(r.actor)}</td>
              <td>${renderStatusBadge(r.state)}</td>
              <td>${esc(r.progress_step || r.message || "-")}</td>
              <td>${esc(r.started)}</td>
              <td>${esc(r.finished || "-")}</td>
              <td class="wraptext">${esc(r.result_summary || r.message || "-")}</td>
              <td>${ops.join(" ")}</td>
            </tr>
          `;
          })
          .join("")
      : '<tr><td colspan="10" style="text-align:center;color:var(--text-muted)">暂无运行记录</td></tr>';
  }

  await loadSystemStatus();

  clearTimeout(pollTimer);
  if (running) {
    pollTimer = setTimeout(async () => {
      if (typeof pollRefreshHook === "function") {
        await pollRefreshHook();
      } else {
        await Promise.all([loadUpdates(), loadSpecPages(specPage)]);
      }
    }, 2500);
  }
}

export async function showTaskDetail(taskId) {
  const panel = $("taskDetailPanel");
  const body = $("taskDetailBody");
  if (!panel || !body) return;
  panel.classList.remove("hidden");
  body.innerHTML = '<div class="message">正在读取任务详情、重试记录与关联快照…</div>';
  try {
    const d = await request(`/api/update-center/tasks/${taskId}`);
    const t = d.task || {};
    const snaps = d.related_snapshots || [];
    const retryLogs = d.retry_logs || [];
    const snapsHtml = snaps.length
      ? snaps
          .map(
            (s) =>
              `<span class="tag">${esc(s.month)} · ${esc(s.state)} (${fmt(s.row_count)} 行)</span>`,
          )
          .join(" ")
      : '<span style="color:var(--text-muted)">无直接新建的月度快照</span>';
    const retryHtml = retryLogs.length
      ? retryLogs
          .map(
            (x) =>
              `<li>步骤/页码：${esc(x.step || x.page || "-")} · 原因：${esc(x.error || "-")}（${esc(x.time || x.at || "-")}）</li>`,
          )
          .join("")
      : "<li>本次任务执行期间无瞬时网络重试记录</li>";

    body.innerHTML = `
      <div class="quality-grid" style="margin-bottom: 12px">
        <div class="quality-item"><small>任务编号与类型</small><b>#${t.id} · ${esc(t.label || t.kind)}</b></div>
        <div class="quality-item"><small>数据源站点</small><b>${esc(t.source || "-")}</b></div>
        <div class="quality-item"><small>触发人 / 执行状态</small><b>${esc(t.actor)} · ${esc(t.state)}</b></div>
        <div class="quality-item"><small>开始 / 结束时间</small><b>${esc(t.started)} ~ ${esc(t.finished || "运行中")}</b></div>
        <div class="quality-item"><small>当前阶段 / 步骤</small><b>${esc(t.progress_step || "-")}</b></div>
        <div class="quality-item"><small>记录到的瞬时重试次数</small><b>${fmt(d.retry_attempts_logged || 0)} 次</b></div>
      </div>
      <div class="message" style="margin-bottom: 10px">
        <div><b>结果摘要：</b>${esc(t.result_summary || t.message || "-")}</div>
        ${t.error_detail ? `<div style="margin-top:4px;color:var(--status-danger)"><b>失败/异常原因：</b>${esc(t.error_detail)}</div>` : ""}
        <div style="margin-top:4px"><b>数据影响范围：</b>${esc(t.impact_scope || "-")}</div>
        <div style="margin-top:6px"><b>关联月度快照：</b>${snapsHtml}</div>
      </div>
      <ul class="warnings" style="margin-top: 6px">${retryHtml}</ul>
    `;
  } catch (err) {
    body.innerHTML = `<div class="message error">${esc(err.message)}</div>`;
  }
}

export async function retryTaskById(taskId) {
  try {
    const res = await request(`/api/update-center/tasks/${taskId}/retry`, {
      method: "POST",
    });
    showToast(`已触发任务 #${taskId} 的重试/续跑（新任务 #${res.id}）`, "info");
    await Promise.all([loadUpdates(), loadSpecPages(specPage)]);
  } catch (err) {
    showToast(err.message, "error");
  }
}

export async function runUpdateJob(kind, body = null) {
  if ($("updateMsg")) {
    $("updateMsg").className = "message";
    $("updateMsg").textContent = "已启动后台检查任务，正在刷新运行状态…";
  }
  try {
    let url = `/api/update-center/run/${kind}`;
    const params = new URLSearchParams();
    if (body && Array.isArray(body.series_ids) && body.series_ids.length) {
      params.set("sid", String(body.series_ids[0]));
    } else if (body && body.sid) {
      params.set("sid", String(body.sid));
    }
    if (body && body.limit && Number(body.limit) > 0) {
      params.set("limit", String(body.limit));
    }
    const qs = params.toString();
    if (qs) url += `?${qs}`;

    await request(url, {
      method: "POST",
    });
    await Promise.all([loadUpdates(), loadSpecPages(kind === "transfer" ? 1 : specPage)]);
  } catch (e) {
    if ($("updateMsg")) {
      $("updateMsg").className = "message error";
      $("updateMsg").textContent = e.message;
    }
  }
}

export async function searchCarCatalog() {
  const q = ($("carSearch")?.value || "").trim();
  const d = await request(
    `/api/update-center/autohome/search?q=${encodeURIComponent(q)}`,
  );
  const items = Array.isArray(d) ? d : d.items || [];
  if (!items.length) {
    if ($("carPick")) {
      $("carPick").innerHTML = '<option value="">未找到匹配车系</option>';
    }
    if ($("carFeedback")) {
      $("carFeedback").className = "message error";
      $("carFeedback").textContent =
        "目录中未找到匹配车系，可直接输入汽车之家车系编号（如 692、5765）抓取。";
    }
    return;
  }
  if ($("carPick")) {
    $("carPick").innerHTML = items
      .map(
        (x) =>
          `<option value="${esc(x.sid)}">${esc(x.name)}（编号 ${esc(x.sid)} · ${esc(x.brand || "未知品牌")}）</option>`,
      )
      .join("");
  }
  if ($("carId")) $("carId").value = items[0].sid;
  if ($("carFeedback")) {
    $("carFeedback").className = "message";
    $("carFeedback").textContent =
      `检索到 ${items.length} 个候选车系，已默认选中 ${items[0].name}（车系编号 ${items[0].sid}）。`;
  }
}

export async function loadSpecPages(page = 1) {
  if (!hasRole("admin")) return;
  specPage = Math.max(1, page);
  const q = $("specFilter")?.value.trim() || "";
  const status = $("specStatus")?.value || "";
  const d = await request(
    `/api/update-center/autohome/summary?q=${encodeURIComponent(q)}&status=${encodeURIComponent(status)}&page=${specPage}&size=12`,
  );
  const totalPages = Math.max(1, Math.ceil((d.filtered || 0) / (d.size || 12)));
  if ($("specInfo")) {
    $("specInfo").textContent =
      `共筛选出 ${fmt(d.filtered)} 个车系快照 · 已入库新增车型 ${fmt(d.approved_specs)} 款`;
  }
  if ($("specPageInfo")) {
    $("specPageInfo").textContent = `第 ${d.page} / ${totalPages} 页`;
  }
  if ($("prevSpec")) $("prevSpec").disabled = d.page <= 1;
  if ($("nextSpec")) $("nextSpec").disabled = d.page >= totalPages;

  if ($("specRows")) {
    $("specRows").innerHTML = d.items.length
      ? d.items
          .map(
            (r) => `
            <tr>
              <td>#${r.id}</td>
              <td><code>${esc(r.sid)}</code></td>
              <td><b>${esc(r.name)}</b></td>
              <td>${fmt(r.total ?? r.n)}</td>
              <td><b>${fmt(r.added)}</b></td>
              <td>${fmt(r.matched)}</td>
              <td>${fmt(r.exact ?? r.matched)} / ${fmt(r.changed ?? r.issue)}</td>
              <td>${renderStatusBadge(r.status)}</td>
              <td>${esc(r.ts)}</td>
              <td class="wraptext">${esc(r.note || "-")}</td>
              <td>
                <button class="tiny-action" data-view-spec="${r.id}">查看对照</button>
                <button class="tiny-action" type="button" data-update-file="autohome/export?scope=page&amp;idx=${r.id}" data-name="autohome_page.csv">CSV</button>
              </td>
            </tr>
          `,
          )
          .join("")
      : '<tr><td colspan="11" style="text-align:center;color:var(--text-muted)">暂无符合筛选条件的汽车之家车系配置快照</td></tr>';
  }
}

export async function openSpecDetail(id) {
  const d = await request(`/api/update-center/autohome/pages/${id}`);
  if ($("specDialogTitle")) {
    $("specDialogTitle").textContent =
      `${d.name || "车系快照"}（车系编号 ${d.sid || "-"} · 快照 #${d.id || id} · ${d.status}）`;
  }
  if ($("specDialogSub")) {
    $("specDialogSub").textContent =
      `抓取时间：${d.ts || d.at || "-"} · 在售车型 ${fmt(d.total ?? (d.items || []).length)} 款（新增 ${fmt(d.added || 0)} 款，与主表同款 ${fmt(d.matched || 0)} 款，异常隔离 ${fmt(d.issue || 0)} 款）· ${d.note || ""}`;
  }

  const itemsList = d.items || [];
  const tableHtml = itemsList.length
    ? `
      <div class="table-wrap">
        <table>
          <thead><tr><th>specid</th><th>完整车型名称</th><th>官方指导价</th><th>能源类型</th><th>上市时间</th><th>主表对照状态</th><th>差异详情</th></tr></thead>
          <tbody>
            ${itemsList
              .map((r) => {
                const f = r.fields || {};
                const res = r.result || {};
                const diffs = (res.differences || [])
                  .slice(0, 6)
                  .map((df) => `${df.field}: 主表=${df.baseline} vs 网页=${df.captured}`)
                  .join("；");
                return `
                  <tr>
                    <td><code>${esc(r.spec_id)}</code></td>
                    <td><b>${esc(f["车型"] || "-")}</b></td>
                    <td>${esc(f["官方指导价"] || "-")}</td>
                    <td>${renderStatusBadge(f["能源类型"] || "-")}</td>
                    <td>${esc(f["上市时间"] || "-")}</td>
                    <td>${renderStatusBadge(res.status || "-")}</td>
                    <td class="wraptext">${esc(diffs || res.reason || "核心字段一致")}</td>
                  </tr>
                `;
              })
              .join("")}
          </tbody>
        </table>
      </div>
    `
    : '<div class="message">暂无配置明细数据。</div>';

  if ($("specDiffBody")) {
    $("specDiffBody").innerHTML = tableHtml;
  }
  $("specDialog")?.showModal();
}

export function initUpdatesModule() {
  if (updatesInitialized) return;
  updatesInitialized = true;

  // 静态导出和异步渲染的快照、核验文件共用带凭据的二进制下载。
  document.addEventListener("click", async (event) => {
    const button = event.target.closest("button[data-update-file]");
    if (!button || button.disabled || !hasRole("admin")) return;
    button.disabled = true;
    try {
      await downloadWithAuth(
        "/api/update-center/" + button.dataset.updateFile,
        button.dataset.name,
      );
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      button.disabled = false;
    }
  });

  $("bothBtn")?.addEventListener("click", () => runUpdateJob("both"));
  $("verifyBtn")?.addEventListener("click", () => runUpdateJob("verify"));
  $("nextBtn")?.addEventListener("click", () => runUpdateJob("next"));
  $("quickCheck")?.addEventListener("click", () => runUpdateJob("next"));
  $("closeTaskDetailBtn")?.addEventListener("click", () => {
    $("taskDetailPanel")?.classList.add("hidden");
  });

  $("runLogs")?.addEventListener("click", async (e) => {
    const detailId = e.target.getAttribute("data-task-detail");
    const retryId = e.target.getAttribute("data-task-retry");
    if (detailId) {
      await showTaskDetail(detailId);
    } else if (retryId) {
      await retryTaskById(retryId);
    }
  });

  $("saveScheduleBtn")?.addEventListener("click", async () => {
    try {
      await request("/api/update-center/schedule", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          enabled: $("scheduleEnabled")?.checked || false,
          hours: Number($("hours")?.value || 168),
        }),
      });
      if ($("updateMsg")) {
        $("updateMsg").className = "message success";
        $("updateMsg").textContent = "定时采集配置已保存。";
      }
      await loadUpdates();
    } catch (e) {
      if ($("updateMsg")) {
        $("updateMsg").className = "message error";
        $("updateMsg").textContent = e.message;
      }
    }
  });

  $("carBtn")?.addEventListener("click", searchCarCatalog);
  $("carPick")?.addEventListener("change", () => {
    if ($("carPick").value && $("carId")) {
      $("carId").value = $("carPick").value;
    }
  });
  $("captureCarBtn")?.addEventListener("click", () => {
    const raw = ($("carId")?.value || $("carPick")?.value || "").trim();
    const ids = raw
      .split(/[,，\s]+/)
      .map((s) => s.trim())
      .filter(Boolean);
    if (!ids.length) {
      if ($("carFeedback")) {
        $("carFeedback").className = "message error";
        $("carFeedback").textContent =
          "请先检索选择车系，或输入要抓取的车系编号。";
      }
      return;
    }
    if ($("carFeedback")) {
      $("carFeedback").className = "message";
      $("carFeedback").textContent = `已提交车系 ${ids[0]} 的参数采集任务…`;
    }
    runUpdateJob("specs", { series_ids: ids });
  });
  $("batchSpecsBtn")?.addEventListener("click", () =>
    runUpdateJob("specs", { limit: 15 }),
  );
  $("syncCatalogBtn")?.addEventListener("click", () => runUpdateJob("catalog"));
  $("sweepBtn")?.addEventListener("click", () =>
    runUpdateJob("sweep", { limit: 0 }),
  );
  $("stopSweepBtn")?.addEventListener("click", async () => {
    await request("/api/update-center/stop-sweep", { method: "POST" });
    if ($("carFeedback")) {
      $("carFeedback").className = "message warning";
      $("carFeedback").textContent =
        "已发送停止信号，当前车系抓取完成后将暂停。";
    }
    await loadUpdates();
  });
  $("specSearchBtn")?.addEventListener("click", () => loadSpecPages(1));
  $("prevSpec")?.addEventListener("click", () => loadSpecPages(specPage - 1));
  $("nextSpec")?.addEventListener("click", () => loadSpecPages(specPage + 1));
  $("specRows")?.addEventListener("click", (e) => {
    const id = e.target.getAttribute("data-view-spec");
    if (id) openSpecDetail(id);
  });
  $("closeSpecDialog")?.addEventListener("click", () =>
    $("specDialog")?.close(),
  );
  $("specDialog")?.addEventListener("click", (e) => {
    if (e.target === $("specDialog")) $("specDialog").close();
  });
}
