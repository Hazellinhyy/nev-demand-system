import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'
import { api, post, TOKEN_KEY, VERSION_KEY, activeVersion, message } from '../api'
import type { Versions } from '../api/market'

export interface User {
  id: number
  username: string
  role: 'admin' | 'analyst' | 'viewer'
}
type Notice = { message: string; kind: 'success' | 'error' | 'info' }

export const roleName: Record<User['role'], string> = {
  admin: '系统管理员',
  analyst: '数据分析员',
  viewer: '只读用户',
}
export const useSession = defineStore('session', () => {
  const version = ref<'baseline' | 'extended'>(activeVersion())
  const versions = ref<Versions>()
  const energy = ref('新能源汽车')
  const filters = ref<string[]>([])
  const user = ref<User | null>(null)
  const authOpen = ref(false)
  const admin = computed(() => user.value?.role === 'admin')
  const analyst = computed(() => admin.value || user.value?.role === 'analyst')
  const cutoff = computed(() => versions.value?.[version.value])
  const toast = ref<Notice | null>(null)
  const configError = ref('')
  let toastTimer: number
  let configRequest: AbortController | undefined
  let configToken: string | null = null
  const loggingOut = ref(false)
  let restoring = 0

  function notify(text: string, kind: Notice['kind'] = 'info') {
    toast.value = { message: text, kind }
    window.clearTimeout(toastTimer)
    toastTimer = window.setTimeout(
      () => {
        toast.value = null
      },
      kind === 'error' ? 8000 : 4000,
    )
  }

  async function updateConfig(knownVersions?: Versions) {
    const token = localStorage.getItem(TOKEN_KEY)
    if (!knownVersions && configRequest && configToken === token) return
    configRequest?.abort()
    configToken = token
    const request = new AbortController()
    configRequest = request
    const { signal } = request
    configError.value = ''
    try {
      const [v, f] = await Promise.all([
        knownVersions ?? api<Versions>('/api/versions', { signal }),
        api<{ energy_types: string[] }>('/api/filters', { signal }),
      ])
      if (signal.aborted || token !== localStorage.getItem(TOKEN_KEY)) return
      versions.value = v
      filters.value = f.energy_types
      if (!filters.value.includes(energy.value)) energy.value = '新能源汽车'
    } catch (e) {
      if (!signal.aborted && token === localStorage.getItem(TOKEN_KEY)) configError.value = message(e)
    } finally {
      if (configRequest === request) configRequest = undefined
    }
  }

  watch(
    version,
    (next) => {
      sessionStorage.setItem(VERSION_KEY, next)
      configRequest?.abort()
      configRequest = undefined
      versions.value = undefined
      filters.value = []
      configError.value = ''
    },
    { flush: 'sync' },
  )

  function clear() {
    restoring++
    localStorage.removeItem(TOKEN_KEY)
    user.value = null
  }

  function expired() {
    if (!localStorage.getItem(TOKEN_KEY)) return
    clear()
    authOpen.value = true
    notify('登录已过期，请重新登录', 'error')
  }

  async function login(username: string, password: string, register: boolean) {
    if (register) await post('/api/auth/register', { username, password })
    const result = await post<{ user: User; token: string }>('/api/auth/login', { username, password })
    restoring++
    localStorage.setItem(TOKEN_KEY, result.token)
    user.value = result.user
    authOpen.value = false
    notify('已登录 · ' + result.user.username, 'success')
  }

  async function logout() {
    const token = localStorage.getItem(TOKEN_KEY)
    if (loggingOut.value || !token) return
    loggingOut.value = true
    try {
      await post('/api/auth/logout')
    } catch {
      if (token === localStorage.getItem(TOKEN_KEY)) notify('服务端未确认注销，已清除本机凭据', 'error')
    } finally {
      loggingOut.value = false
      if (token === localStorage.getItem(TOKEN_KEY)) clear()
    }
  }

  async function restore() {
    const id = ++restoring
    const token = localStorage.getItem(TOKEN_KEY)
    user.value = null
    if (!token) return
    const current = () => id === restoring && localStorage.getItem(TOKEN_KEY) === token
    try {
      const result = await api<User>('/api/auth/me')
      if (current()) {
        user.value = result
        authOpen.value = false
      }
    } catch (e) {
      if (current()) notify(message(e), 'error')
    }
  }

  window.addEventListener('nev:unauthorized', expired)
  window.addEventListener('storage', (event) => {
    if (event.key === TOKEN_KEY || event.key === null) {
      void restore()
    }
  })
  return {
    version,
    versions,
    cutoff,
    energy,
    filters,
    user,
    admin,
    analyst,
    authOpen,
    toast,
    configError,
    login,
    logout,
    loggingOut,
    notify,
    restore,
    updateConfig,
  }
})
