import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'
import { api, post, TOKEN_KEY, VERSION_KEY, activeVersion, message } from '../api'
import type { Versions } from '../api/market'

export interface User { id: number; username: string; role: 'admin' | 'analyst' | 'viewer' }
type Notice = { message: string; kind: 'success' | 'error' | 'info' }

export const roleName: Record<User['role'], string> = { admin: '系统管理员', analyst: '数据分析员', viewer: '只读用户' }
export const useSession = defineStore('session', () => {
  const version = ref<'baseline'|'extended'>(activeVersion())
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
  let requestId = 0

  function notify(text: string, kind: Notice['kind'] = 'info') {
    toast.value = { message: text, kind }
    window.clearTimeout(toastTimer)
    toastTimer = window.setTimeout(() => { toast.value = null }, kind === 'error' ? 8000 : 4000)
  }

  async function updateConfig(knownVersions?: Versions) {
    const id = ++requestId
    configError.value = ''
    try {
      const [v, f] = await Promise.all([
        knownVersions ?? api<Versions>('/api/versions'),
        api<{ energy_types: string[] }>('/api/filters'),
      ])
      if (id !== requestId) return
      versions.value = v
      filters.value = f.energy_types
      if (!filters.value.includes(energy.value)) energy.value = '新能源汽车'
    } catch (e) {
      if (id === requestId) configError.value = message(e)
    }
  }

  watch(version, next => {
    sessionStorage.setItem(VERSION_KEY, next)
    void updateConfig()
  }, { flush: 'sync' })

  function clear() {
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
    localStorage.setItem(TOKEN_KEY, result.token)
    user.value = result.user
    authOpen.value = false
    notify('已登录 · ' + result.user.username, 'success')
  }

  async function logout() {
    try { await post('/api/auth/logout') }
    catch { notify('服务端未确认注销，已清除本机凭据', 'error') }
    finally { clear() }
  }

  async function restore() {
    if (!localStorage.getItem(TOKEN_KEY)) { user.value = null; return }
    try { user.value = await api<User>('/api/auth/me') }
    catch (e) { user.value = null; notify(message(e), 'error') }
  }

  window.addEventListener('nev:unauthorized', expired)
  window.addEventListener('storage', event => {
    if (event.key === TOKEN_KEY || event.key === null) {
      user.value = null
      void restore()
    }
  })
  return { version, versions, cutoff, energy, filters, user, admin, analyst, authOpen, toast, configError,
    login, logout, notify, restore, updateConfig }
})
