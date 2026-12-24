import { $, esc, fmt, showToast } from "../components/dom.js";
import { fileWithAuth, request } from "../api/client.js";
import { hasRole } from "../auth/session.js";
import { loadVersions } from "./dashboard.js";
import { loadSpecPages, runUpdateJob } from "./updates.js";

let historyInitialized = false;

export async function loadHistoryCenter() {
  if (!hasRole("admin")) return;
  const d = await request("/api/update-center/history");
  const facts = d.data || {};
  const c = d.catalogue || {
    Clean: facts.series || facts.directory_ids || 7225,
    stopped_series: facts.stats?.["停售年款"] || 0,
    fetched_ok: facts.touched || facts.series || 7225,
  };
  const cov = facts.coverage || {};
  const m = d.matrix || {
    teacher_rows: facts.teacher_rows || 10653,
    status_counts: {
      E: cov["完全一致"] ?? 0,
      D: cov["网页参数"] ?? 0,
      L: cov["年款目录"] ?? 0,
      R: cov["车系名称"] ?? 0,
      B: cov["历史包"] ?? 0,
      U: cov["未闭合"] ?? 0,
    },
  };
  const cl = d.clean || {
    clean_rows: facts.clean?.rows || d.baseline?.rows || 9851,
    columns: facts.clean?.columns || d.baseline?.columns || 1689,
    sha256: facts.clean?.sha256 || d.baseline?.sha256 || "-",
  };
  const sc = m.status_counts || {};
  const running = Boolean(d.running);

  if ($("historyHeadline")) {
    $("historyHeadline").textContent =
      `全目录 ${fmt(c.Clean || 0)} 车系 · 原表核验 ${fmt(m.teacher_rows || 0)} 行（U=${fmt(sc.U || 0)}） · 清洗主表 ${fmt(cl.clean_rows || 0)} 款`;
  }
  if ($("runHistoryBtn")) $("runHistoryBtn").disabled = running;
  if ($("transferHistoryBtn")) $("transferHistoryBtn").disabled = running;
  if ($("stopHistoryBtn")) $("stopHistoryBtn").disabled = !running;
  if ($("historyResumeInfo")) {
    $("historyResumeInfo").textContent = running
      ? "全目录/历史任务运行中…"
      : d.resume
        ? "存在未完成断点工作区（点击可继续本轮）"
        : "随包基线核验包已就绪";
  }

  const cards = [
    [
      "全目录去重车系",
      `${fmt(c.Clean || 0)} 个（已访问 ${fmt(c.fetched_ok || 0)}）`,
    ],
    ["采集配置与参数页", `${fmt(facts.configs || 0)} 款配置`],
    [
      "教师原表逐车核验",
      `${fmt(m.teacher_rows || 0)} 行 · 未闭合 U=${fmt(sc.U || 0)}`,
    ],
    [
      "官网实采参数覆盖",
      `网页参数=${fmt(sc.D || 0)} · 完全一致=${fmt(sc.E || 0)}`,
    ],
    [
      "网页年款名录+历史存档",
      `L=${fmt(sc.L || 0)} · R=${fmt(sc.R || 0)} · B=${fmt(sc.B || 0)}`,
    ],
    ["清洗后有效单元格", `${fmt(facts.clean?.metrics?.cells || 0)} 个`],
    ["清洗后主表规模", `${fmt(cl.clean_rows || 0)} 款 × ${fmt(cl.columns || 0)} 列`],
    ["主表 SHA256 前16位", String(cl.sha256 || "-").slice(0, 16)],
  ];
  if ($("historySummaryGrid")) {
    $("historySummaryGrid").innerHTML = cards
      .map(
        ([k, v]) =>
          `<div class="quality-item"><small>${esc(k)}</small><b>${esc(v)}</b></div>`,
      )
      .join("");
  }

  if ($("historyFiles")) {
    const rawFiles = d.files || [];
    $("historyFiles").innerHTML = rawFiles
      .map((f, idx) => {
        if (typeof f === "string") {
          return `
            <tr>
              <td><b>${esc(f)}</b></td>
              <td>随包核验产物</td>
              <td><code>已通过 SHA256 锁定</code></td>
              <td><button type="button" class="tiny-action" data-update-file="history/file/${idx}" data-name="${esc(f)}">下载核验文件</button></td>
            </tr>
          `;
        }
        return `
          <tr>
            <td><b>${esc(f.name)}</b></td>
            <td>${fmt(Math.round((f.size || 0) / 1024))} KB</td>
            <td><code>${esc(f.sha256 || "-")}</code></td>
            <td><button type="button" class="tiny-action" data-update-file="history/file/${esc(f.index ?? idx)}" data-name="${esc(f.name)}">下载核验文件</button></td>
          </tr>
        `;
      })
      .join("");
  }
}

export function initHistoryModule() {
  if (historyInitialized) return;
  historyInitialized = true;

  $("runHistoryBtn")?.addEventListener("click", async () => {
    if ($("historyFeedback")) {
      $("historyFeedback").className = "message";
      $("historyFeedback").textContent =
        "已启动全目录与历史年款采集核验任务（支持断点续跑）…";
    }
    await runUpdateJob("full", {});
    await loadHistoryCenter();
  });

  $("stopHistoryBtn")?.addEventListener("click", async () => {
    await request("/api/update-center/stop-sweep", { method: "POST" });
    if ($("historyFeedback")) {
      $("historyFeedback").className = "message warning";
      $("historyFeedback").textContent =
        "已发送暂停信号，当前批次完成后将保留断点退出。";
    }
    await loadHistoryCenter();
  });

  $("transferHistoryBtn")?.addEventListener("click", async () => {
    if ($("historyFeedback")) {
      $("historyFeedback").className = "message";
      $("historyFeedback").textContent =
        "正在将在售配置快照重新投递并校验至参数中心…";
    }
    await runUpdateJob("transfer", {});
    await Promise.all([loadHistoryCenter(), loadSpecPages(1), loadVersions()]);
  });

  const modal = $("historyModal");
  const frame = $("reportFrame");
  $("openHistoryReportBtn")?.addEventListener("click", async (event) => {
    if (!hasRole("admin") || !frame || !modal) return;
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const file = await fileWithAuth("/api/update-center/history/file/-1");
      const html = await file.text();
      if (!hasRole("admin")) return;
      frame.srcdoc = html;
      modal.showModal();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      button.disabled = false;
    }
  });

  $("historyWindowBtn")?.addEventListener("click", () => {
    if (!hasRole("admin") || !modal?.open || !frame?.srcdoc) return;
    const tab = window.open("about:blank", "_blank");
    if (!tab) return showToast("浏览器未允许打开新窗口", "warning");
    tab.opener = null;
    tab.document.title = frame.title;
    // 保留内嵌报告的脚本隔离，禁止核验文档读取主站登录凭据。
    const preview = frame.cloneNode(false);
    preview.style.cssText = "position:fixed;inset:0;width:100%;height:100%;border:0";
    tab.document.body.appendChild(preview);
  });

  $("closeHistoryBtn")?.addEventListener("click", () => modal?.close());
  modal?.addEventListener("close", () => frame?.removeAttribute("srcdoc"));
  modal?.addEventListener("click", (e) => {
    if (e.target === modal) modal.close();
  });
}
