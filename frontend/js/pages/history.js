import { $, esc, fmt } from "../components/dom.js";
import { request } from "../api/client.js";
import { hasRole } from "../auth/session.js";
import { loadVersions } from "./dashboard.js";
import { loadSpecPages, runUpdateJob } from "./updates.js";

let historyInitialized = false;

export async function loadHistoryCenter() {
  if (!hasRole("admin")) return;
  const d = await request("/api/update-center/history");
  const c = d.catalogue || {};
  const m = d.matrix || {};
  const cl = d.clean || {};
  const sc = m.status_counts || {};
  const running = d.running;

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
      : `断点缓存：车系页 ${fmt(d.resume?.catalog_done || 0)} 个 · 年款配置包 ${fmt(d.resume?.year_done || 0)} 份`;
  }

  const cards = [
    [
      "全目录去重车系",
      `${fmt(c.Clean || 0)} 个（含停售 ${fmt(c.stopped_series || 0)}）`,
    ],
    ["实采成功车系", `${fmt(c.fetched_ok || 0)} 个（受限 0）`],
    [
      "教师原表逐车核验",
      `${fmt(m.teacher_rows || 0)} 行 · 未闭合 U=${fmt(sc.U || 0)}`,
    ],
    [
      "官网实采参数覆盖",
      `E=${fmt(sc.E || 0)} 完全一致 · D=${fmt(sc.D || 0)} 实采修订`,
    ],
    [
      "网页年款名录+历史存档",
      `L=${fmt(sc.L || 0)} · R=${fmt(sc.R || 0)} · B=${fmt(sc.B || 0)}`,
    ],
    ["历史参数包归档", `${fmt(d.archive?.matched_specids || 0)} 款精确命中`],
    ["清洗后主表规模", `${fmt(cl.clean_rows || 0)} 款 × ${fmt(cl.columns || 0)} 列`],
    ["主表 SHA256 前16位", (cl.sha256 || "-").slice(0, 16)],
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

  $("openHistoryReportBtn")?.addEventListener("click", () => {
    if ($("reportFrame")) {
      $("reportFrame").src = "/api/update-center/history/file/-1";
    }
    $("historyModal")?.showModal();
  });

  $("closeHistoryBtn")?.addEventListener("click", () => {
    $("historyModal")?.close();
    if ($("reportFrame")) $("reportFrame").src = "about:blank";
  });

  $("historyModal")?.addEventListener("click", (e) => {
    if (e.target === $("historyModal")) {
      $("historyModal").close();
      if ($("reportFrame")) $("reportFrame").src = "about:blank";
    }
  });
}
