import { showToast } from "../components/dom.js";

let authToken = localStorage.getItem("nev_auth_token") || "";
let activeVersion = sessionStorage.getItem("nev-version") || "extended";
let unauthorizedHandler = null;
const pendingControllers = new Map();

export function getAuthToken() {
  return authToken;
}

export function setAuthToken(token) {
  authToken = token || "";
  if (authToken) {
    localStorage.setItem("nev_auth_token", authToken);
  } else {
    localStorage.removeItem("nev_auth_token");
  }
}

export function getActiveVersion() {
  if (!["baseline", "extended"].includes(activeVersion)) {
    activeVersion = "extended";
  }
  return activeVersion;
}

export function setActiveVersion(version) {
  activeVersion = ["baseline", "extended"].includes(version)
    ? version
    : "extended";
  sessionStorage.setItem("nev-version", activeVersion);
  return activeVersion;
}

export function onUnauthorized(handler) {
  unauthorizedHandler = handler;
}

export function cancelRequest(cancelKey) {
  const prev = pendingControllers.get(cancelKey);
  if (prev) {
    prev.abort();
    pendingControllers.delete(cancelKey);
  }
}

export async function request(url, options = {}) {
  const { cancelKey, ...fetchOptions } = options;
  let signal = fetchOptions.signal;

  if (cancelKey) {
    cancelRequest(cancelKey);
    const controller = new AbortController();
    pendingControllers.set(cancelKey, controller);
    signal = controller.signal;
  }

  const headers = {
    ...(fetchOptions.headers || {}),
    "X-NEV-Version": getActiveVersion(),
  };
  if (authToken) {
    headers.Authorization = `Bearer ${authToken}`;
  }

  try {
    const res = await fetch(url, { ...fetchOptions, headers, signal });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      if (
        res.status === 401 &&
        authToken &&
        !url.includes("/api/auth/login") &&
        typeof unauthorizedHandler === "function"
      ) {
        unauthorizedHandler();
      }
      throw new Error(data.detail || `请求失败 (${res.status})`);
    }
    return data;
  } finally {
    if (cancelKey && pendingControllers.get(cancelKey)?.signal === signal) {
      pendingControllers.delete(cancelKey);
    }
  }
}

export async function fileWithAuth(url) {
  if (!url.startsWith("/api/")) throw new Error("仅支持本站文件接口");
  const token = authToken;
  const res = await fetch(url, {
    redirect: "error",
    headers: {
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      "X-NEV-Version": getActiveVersion(),
    },
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    if (
      res.status === 401 &&
      token && token === authToken &&
      typeof unauthorizedHandler === "function"
    ) {
      unauthorizedHandler();
    }
    throw new Error(data.detail || `导出失败 (${res.status})`);
  }
  const blob = await res.blob();
  if (token !== authToken) throw new Error("登录状态已变化，请重试");
  return blob;
}

export async function downloadWithAuth(url, fallbackFilename) {
  const blob = await fileWithAuth(url);
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = fallbackFilename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  showToast(`已导出 ${fallbackFilename}`, "success");
}
