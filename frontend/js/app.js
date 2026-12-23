import { $, showToast } from "./components/dom.js";
import { initShellNavigation } from "./components/shell.js";
import {
  getCurrentUser,
  hasRole,
  initAuthModule,
  onRoleChange,
  restoreSession,
} from "./auth/session.js";
import {
  initDashboardModule,
  loadVersions,
} from "./pages/dashboard.js";
import { initQualityModule, loadQuality } from "./pages/quality.js";
import {
  initMarketModule,
  loadEnergyFilters,
  loadVehicles,
  refreshDashboard,
} from "./pages/market.js";
import { initForecastModule, runForecast } from "./pages/forecast.js";
import {
  initExperimentsModule,
  loadForecastRuns,
  runCompare,
} from "./pages/experiments.js";
import { initDatasetsModule, loadDatasets } from "./pages/datasets.js";
import {
  getSpecPage,
  initUpdatesModule,
  loadSpecPages,
  loadUpdates,
  setPollRefreshHook,
} from "./pages/updates.js";
import { initHistoryModule, loadHistoryCenter } from "./pages/history.js";
import { initUsersModule, loadUsers } from "./pages/users.js";

let appInitialized = false;

async function safeRun(label, fn) {
  try {
    return await fn();
  } catch (err) {
    console.error(`[NEV] ${label} 执行异常:`, err);
    showToast(`${label}失败：${err.message || "未知错误"}`, "error");
    return null;
  }
}

export async function refreshRoleSections() {
  const user = getCurrentUser();
  if (!user) return;
  const role = user.role;

  if (role === "admin" || role === "analyst") {
    await safeRun("加载候选车型列表", loadVehicles);
    if ($("compareVehicleInput") && !$("compareVehicleInput").value) {
      $("compareVehicleInput").value = "Model Y";
    }
    await Promise.all([
      safeRun("运行多模型对比实验", runCompare),
      safeRun("加载数据集归档", loadDatasets),
      safeRun("加载实验记录", loadForecastRuns),
    ]);
  } else if (role === "viewer") {
    await safeRun("加载公开实验记录", loadForecastRuns);
  }

  if (role === "admin") {
    await Promise.all([
      safeRun("加载用户列表", loadUsers),
      safeRun("加载数据更新中心", loadUpdates),
      safeRun("加载汽车之家参数快照", () => loadSpecPages(1)),
      safeRun("加载全目录与历史年款核验", loadHistoryCenter),
    ]);
  }
}

export async function bootstrapApp() {
  if (appInitialized) return;
  appInitialized = true;

  // 1. 初始化后台壳层与各业务模块 DOM 事件（每个模块仅绑定一次）
  initShellNavigation();
  initAuthModule();
  initDashboardModule({
    onVersionChanged: async () => {
      await Promise.all([
        safeRun("刷新版本元数据", loadVersions),
        safeRun("刷新市场总览", refreshDashboard),
        safeRun("刷新数据质量看板", loadQuality),
      ]);
      if (hasRole("admin", "analyst")) {
        await Promise.all([
          safeRun("刷新候选车型", loadVehicles),
          safeRun("刷新单车预测", runForecast),
          safeRun("刷新算法对比", runCompare),
        ]);
      }
    },
  });
  initMarketModule({
    onEnergyFilterChange: async () => {
      if (hasRole("admin", "analyst")) {
        await safeRun("按能源范围刷新候选车型", loadVehicles);
      }
    },
  });
  initForecastModule();
  initExperimentsModule();
  initDatasetsModule();
  initUpdatesModule();
  initHistoryModule();
  initUsersModule();
  initQualityModule();

  // 2. 注册后台采集轮询刷新钩子与登录态切换钩子
  setPollRefreshHook(async () => {
    await Promise.all([
      safeRun("刷新版本状态", loadVersions),
      safeRun("刷新更新中心", loadUpdates),
      safeRun("刷新参数快照页", () => loadSpecPages(getSpecPage())),
      safeRun("刷新全目录核验状态", loadHistoryCenter),
    ]);
  });

  onRoleChange(async (user) => {
    if (user) {
      await refreshRoleSections();
      if (hasRole("admin", "analyst")) {
        await safeRun("运行默认车型预测", runForecast);
      }
    }
  });

  // 3. 首次启动加载筛选器与首屏公开数据
  await safeRun("加载能源类型筛选器", loadEnergyFilters);
  await Promise.all([
    safeRun("恢复登录会话", restoreSession),
    safeRun("加载版本信息", loadVersions),
    safeRun("加载市场驾驶舱", refreshDashboard),
    safeRun("加载数据质量看板", loadQuality),
  ]);

  await refreshRoleSections();
  if (hasRole("admin", "analyst")) {
    await safeRun("运行默认车型预测", runForecast);
  }
}
