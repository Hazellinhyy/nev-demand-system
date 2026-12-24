export const TOKEN_KEY = 'nev_auth_token'
export const VERSION_KEY = 'nev-version'
export const activeVersion = () =>
  sessionStorage.getItem(VERSION_KEY) === 'baseline' ? 'baseline' : 'extended'
export const message = (error: unknown) => (error instanceof Error ? error.message : String(error))

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    reason: string,
  ) {
    super(reason)
  }
}

// 切换账号或权限时同时中止该身份发出的所有读取、下载和后续动作。
let sessionRequests = new AbortController()
export function cancelSessionRequests() {
  sessionRequests.abort()
  sessionRequests = new AbortController()
}

function checkSession(token: string | null, signal: AbortSignal) {
  signal.throwIfAborted()
  if (token !== localStorage.getItem(TOKEN_KEY)) throw new Error('登录状态变更，请刷新重试')
}

export function query(params: Record<string, unknown>): string {
  const pairs = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value != null && value !== '') pairs.set(key, String(value))
  }
  return pairs.size ? '?' + pairs.toString() : ''
}

export async function request(url: string, options: RequestInit = {}): Promise<Response> {
  if (!url.startsWith('/api/')) throw new Error('请求地址超出本地接口范围')
  const headers = new Headers(options.headers)
  const token = localStorage.getItem(TOKEN_KEY)
  headers.set('X-NEV-Version', activeVersion())
  if (token) headers.set('Authorization', 'Bearer ' + token)
  if (typeof options.body === 'string' && !headers.has('Content-Type'))
    headers.set('Content-Type', 'application/json')
  const signal = options.signal
    ? AbortSignal.any([options.signal, sessionRequests.signal])
    : sessionRequests.signal
  const res = await fetch(url, { ...options, signal, headers, redirect: 'error' })
  checkSession(token, signal)
  if (!res.ok) {
    const detail = (await res.json().catch(() => ({}))).detail
    checkSession(token, signal)
    if (token && url !== '/api/auth/login') {
      if (res.status === 401 || (res.status === 403 && url === '/api/auth/me')) {
        window.dispatchEvent(new Event('nev:unauthorized'))
      } else if (res.status === 403) {
        window.dispatchEvent(new Event('nev:forbidden'))
      }
    }
    const reason = Array.isArray(detail)
      ? url.startsWith('/api/auth/') ||
        url.startsWith('/api/admin/users') ||
        url.startsWith('/api/admin/audit-logs')
        ? '请检查输入内容及格式'
        : detail.map((v) => v.msg).join(' / ')
      : detail
    throw new ApiError(
      res.status,
      reason || (res.status === 403 ? '当前账号无权执行此操作' : '请求失败 (' + res.status + ')'),
    )
  }
  return res
}

export async function api<T = unknown>(url: string, options?: RequestInit): Promise<T> {
  const token = localStorage.getItem(TOKEN_KEY)
  const identity = sessionRequests.signal
  const response = await request(url, options)
  const body = response.status === 204 ? undefined : await response.json()
  checkSession(token, identity)
  return body as T
}

export const post = <T = unknown>(url: string, body?: unknown) =>
  api<T>(url, { method: 'POST', body: JSON.stringify(body) })

export const patch = <T = unknown>(url: string, body: unknown) =>
  api<T>(url, { method: 'PATCH', body: JSON.stringify(body) })

export async function download(url: string, filename: string, signal: AbortSignal) {
  const token = localStorage.getItem(TOKEN_KEY)
  const version = activeVersion()
  const identity = sessionRequests.signal
  const blob = await (await request(url, { signal })).blob()
  if (
    identity.aborted ||
    signal.aborted ||
    token !== localStorage.getItem(TOKEN_KEY) ||
    version !== activeVersion()
  )
    return
  const link = document.createElement('a')
  const objectUrl = URL.createObjectURL(blob)
  link.href = objectUrl
  link.download = filename
  document.body.append(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(objectUrl), 30000)
}
