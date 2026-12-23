import { $, showToast } from "../components/dom.js";
import {
  getAuthToken,
  setAuthToken,
  onUnauthorized,
  request,
} from "../api/client.js";

let authMode = "login";
let currentUser = null;
let authInitialized = false;
let roleChangeCallback = null;

export function getCurrentUser() {
  return currentUser;
}

export function hasRole(...roles) {
  if (!currentUser || !currentUser.role) return false;
  return roles.includes(currentUser.role);
}

export function onRoleChange(callback) {
  roleChangeCallback = callback;
}

export function openAuthModal(mode = "login") {
  setAuthMode(mode);
  if ($("authModal")) {
    $("authModal").classList.remove("hidden");
  }
}

export function setAuthMode(mode) {
  authMode = mode;
  $("loginTab")?.classList.toggle("active", mode === "login");
  $("registerTab")?.classList.toggle("active", mode === "register");
  if ($("authTitle")) {
    $("authTitle").textContent = mode === "login" ? "用户登录" : "注册新账号";
  }
  if ($("authSubmitBtn")) {
    $("authSubmitBtn").textContent =
      mode === "login" ? "立即登录" : "注册并登录";
  }
  if ($("authMessage")) {
    $("authMessage").className = "message";
    $("authMessage").textContent =
      mode === "login"
        ? "请输入已注册的用户名和密码。"
        : "首个注册账号自动成为管理员（admin），后续注册账号默认为只读访客（viewer）。";
  }
}

export function applyRoleUI() {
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
    if ($("userLabel")) {
      $("userLabel").textContent =
        `${currentUser.username}（${roleMap[role] || role}）`;
    }
    $("openAuthBtn")?.classList.add("hidden");
    $("logoutBtn")?.classList.remove("hidden");
  } else {
    if ($("userLabel")) {
      $("userLabel").textContent = "未登录（访客只读）";
    }
    $("openAuthBtn")?.classList.remove("hidden");
    $("logoutBtn")?.classList.add("hidden");
  }

  if ($("permissionBanner")) {
    if (!role) {
      $("permissionBanner").classList.remove("hidden");
      if ($("permissionBannerText")) {
        $("permissionBannerText").textContent =
          "当前为访客只读模式：可浏览市场总览、能源结构与数据质量看板；登录后可使用单车销量预测、8 算法统一对比、实验导出及数据集管理。";
      }
      $("bannerLoginBtn")?.classList.remove("hidden");
    } else if (role === "viewer") {
      $("permissionBanner").classList.remove("hidden");
      if ($("permissionBannerText")) {
        $("permissionBannerText").textContent =
          "当前账号为只读访客（viewer）：可浏览市场总览与管理员已发布的对比实验记录；如需运行预测或上传数据集，请联系管理员提升为数据分析员（analyst）。";
      }
      $("bannerLoginBtn")?.classList.add("hidden");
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

export function handleExpiredSession() {
  if (!getAuthToken()) return;
  setAuthToken("");
  currentUser = null;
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

export async function restoreSession() {
  if (!getAuthToken()) {
    currentUser = null;
    applyRoleUI();
    return null;
  }
  try {
    currentUser = await request("/api/auth/me");
  } catch {
    setAuthToken("");
    currentUser = null;
  }
  applyRoleUI();
  return currentUser;
}

export async function submitAuth() {
  const username = ($("authUsername")?.value || "").trim();
  const password = $("authPassword")?.value || "";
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
    setAuthToken(login.token);
    currentUser = login.user;
    if ($("authPassword")) $("authPassword").value = "";
    $("authModal")?.classList.add("hidden");
    showToast(`欢迎回来，${currentUser.username}`, "success");
    applyRoleUI();
    if (typeof roleChangeCallback === "function") {
      await roleChangeCallback(currentUser);
    }
  } catch (e) {
    if (msg) {
      msg.className = "message error";
      msg.textContent = e.message;
    }
  }
}

export async function logout() {
  try {
    await request("/api/auth/logout", { method: "POST" });
  } catch {}
  setAuthToken("");
  currentUser = null;
  showToast("已安全退出登录", "info");
  applyRoleUI();
  if (typeof roleChangeCallback === "function") {
    await roleChangeCallback(null);
  }
}

export function initAuthModule() {
  if (authInitialized) return;
  authInitialized = true;

  onUnauthorized(handleExpiredSession);

  $("openAuthBtn")?.addEventListener("click", () => openAuthModal("login"));
  $("bannerLoginBtn")?.addEventListener("click", () => openAuthModal("login"));
  $("closeAuthBtn")?.addEventListener("click", () =>
    $("authModal")?.classList.add("hidden"),
  );
  $("authModal")?.addEventListener("click", (e) => {
    if (e.target === $("authModal")) {
      $("authModal").classList.add("hidden");
    }
  });
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("authModal")?.classList.contains("hidden")) {
      $("authModal").classList.add("hidden");
    }
  });

  $("loginTab")?.addEventListener("click", () => setAuthMode("login"));
  $("registerTab")?.addEventListener("click", () => setAuthMode("register"));
  $("authSubmitBtn")?.addEventListener("click", submitAuth);
  $("logoutBtn")?.addEventListener("click", logout);
}
