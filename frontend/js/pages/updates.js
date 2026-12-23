import { $, esc, fmt, renderStatusBadge } from "../components/dom.js";
import { request } from "../api/client.js";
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

export async function loadUpdates() {
  if (!hasRole("admin")) return;
  const d = await request("/api/update-center/summary");
  if ($("scheduleEnabled")) {
    $("scheduleEnabled").checked = Boolean(d.config.enabled);
  }
  if ($("hours")) {
    $("hours").value = d.config.hours;
  }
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
  if ($("scheduleHint")) {
    $("scheduleHint").textContent = running
      ? "后台任务运行中…"
      : d.config.enabled
        ? `下次自动检查：${d.config.next_run || "即将执行"}`
        : "定时关闭";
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
    $("sourceGate").textContent = d.gate_reason;
  }

  const ah = d.autohome || {};
  if ($("specHeadline")) {
    $("specHeadline").textContent =
      `已入库车系 ${fmt(ah.approved_series || 0)} 个 / 新增配置 ${fmt(ah.approved_specs || 0)} 款 · 隔离 ${fmt(ah.flagged_pages || 0)} 个车系（主表 ${fmt(ah.clean_rows || 0)} 款 × ${fmt(ah.clean_cols || 0)} 列）`;
  }

  if ($("snapshots")) {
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
  }

  if ($("runLogs")) {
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
  }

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

export async function runUpdateJob(kind, body = null) {
  if ($("updateMsg")) {
    $("updateMsg").className = "message";
    $("updateMsg").textContent = "已启动后台检查任务，正在刷新运行状态…";
  }
  try {
    await request(`/api/update-center/run/${kind}`, {
      method: "POST",
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : null,
    });
    await Promise.all([loadUpdates(), loadSpecPages(specPage)]);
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
  if (!d.items.length) {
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
    $("carPick").innerHTML = d.items
      .map(
        (x) =>
          `<option value="${esc(x.sid)}">${esc(x.name)}（编号 ${esc(x.sid)} · ${esc(x.brand || "未知品牌")}）</option>`,
      )
      .join("");
  }
  if ($("carId")) $("carId").value = d.items[0].sid;
  if ($("carFeedback")) {
    $("carFeedback").className = "message";
    $("carFeedback").textContent =
      `检索到 ${d.items.length} 个候选车系，已默认选中 ${d.items[0].name}（车系编号 ${d.items[0].sid}）。`;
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
  const totalPages = Math.max(1, Math.ceil((d.filtered || 0) / d.size));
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
}

export async function openSpecDetail(id) {
  const d = await request(`/api/update-center/autohome/pages/${id}`);
  if ($("specDialogTitle")) {
    $("specDialogTitle").textContent =
      `${d.name}（车系编号 ${d.sid} · 快照 #${d.id} · ${d.status}）`;
  }
  if ($("specDialogSub")) {
    $("specDialogSub").textContent =
      `抓取时间：${d.ts} · 在售车型 ${fmt(d.total)} 款（新增 ${fmt(d.added)} 款，与主表同款 ${fmt(d.matched)} 款，异常隔离 ${fmt(d.issue || 0)} 款）· ${d.note || ""}`;
  }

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

  if ($("specDiffBody")) {
    $("specDiffBody").innerHTML = matchedBlocks + issueRows + addedRows;
  }
  $("specDialog")?.showModal();
}

export function initUpdatesModule() {
  if (updatesInitialized) return;
  updatesInitialized = true;

  $("bothBtn")?.addEventListener("click", () => runUpdateJob("both"));
  $("verifyBtn")?.addEventListener("click", () => runUpdateJob("verify"));
  $("nextBtn")?.addEventListener("click", () => runUpdateJob("next"));
  $("quickCheck")?.addEventListener("click", () => runUpdateJob("next"));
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
      $("carFeedback").textContent = `已提交车系 ${ids.join(", ")} 的参数采集任务…`;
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
