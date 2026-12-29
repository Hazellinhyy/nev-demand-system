import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'
import { api, post, TOKEN_KEY, VERSION_KEY, activeVersion, cancelSessionRequests, message } from '../api'
import type { Versions } from '../api/market'

export interface User {
  id: number
  username: string
  role: 'admin' | 'analyst' | 'viewer'
  must_change_password?: boolean
}
type FilterOptions = {
  version_key: 'baseline' | 'extended'
  version_digest: string
  energy_types: string[]
}

export function samePublication(a: Versions | undefined, b: Versions) {
  return (
    a?.baseline_digest === b.baseline_digest &&
    a?.extended_digest === b.extended_digest &&
    a?.baseline === b.baseline &&
    a?.extended === b.extended &&
    a?.spec_revision === b.spec_revision &&
    a?.approved_specs === b.approved_specs
  )
}

type Notice = { message: string; kind: 'success' | 'error' | 'info' }

export const roleName: Record<User['role'], string> = {
  admin: '管理员',
  analyst: '分析员',
  viewer: '普通用户',
}
export const DEFAULT_ENERGY = '新能源汽车'
export const useSession = defineStore('session', () => {
  const version = ref<'baseline' | 'extended'>(activeVersion())
  const versions = ref<Versions>()
  // 由服务端确认是独立的临时库，不根据地址或本地存储判断。
  const showcase = ref(false)
  const revision = ref(0)
  const energy = ref(sessionStorage.getItem('nev-energy') || DEFAULT_ENERGY)
  watch(energy, (value) => sessionStorage.setItem('nev-energy', value))
  const filters = ref<string[]>([])
  const user = ref<User | null>(null)
  const authOpen = ref(false)
  const authNotice = ref('')
  const destination = ref<{ path: string; query: Record<string, string>; accountId?: number }>()
  const signedIn = computed(() => !!user.value && !user.value.must_change_password)
  const admin = computed(() => signedIn.value && user.value?.role === 'admin')
  const analyst = computed(() => admin.value || (signedIn.value && user.value?.role === 'analyst'))
  const cutoff = computed(() => versions.value?.[version.value])
  const toast = ref<Notice | null>(null)
  const configError = ref('')
  let toastTimer: number
  let configRequest: AbortController | undefined
  let configToken: string | null = null
  const loggingOut = ref(false)
  let refreshing: Promise<void> | undefined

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

  async function updateConfig(knownVersions?: Versions, checkPublication = false) {
    const token = localStorage.getItem(TOKEN_KEY)
    if (!knownVersions && configRequest && configToken === token) return
    configRequest?.abort()
    configToken = token
    const request = new AbortController()
    configRequest = request
    const { signal } = request
    configError.value = ''
    try {
      const previous = versions.value
      const scope = version.value
      const digest = (v: Versions) => (scope === 'baseline' ? v.baseline_digest : v.extended_digest)
      const current = () => !signal.aborted && token === localStorage.getItem(TOKEN_KEY)
      const loadFilters = () => api<FilterOptions>('/api/filters', { signal })
      // 两个请求跨越一次发布时，整组重读一次，不能把旧版筛选项配给新数据。
      for (let attempt = 0; attempt < 2; attempt++) {
        const [v, initial] = await Promise.all([
          (!attempt && knownVersions) || api<Versions>('/api/versions', { signal }),
          !attempt && checkPublication && previous ? undefined : loadFilters(),
        ])
        if (!current()) return
        if (typeof v.showcase === 'boolean') showcase.value = v.showcase
        if (!attempt && checkPublication && samePublication(previous, v)) return
        const f = initial ?? (await loadFilters())
        if (!current()) return
        if (!digest(v) || f.version_key !== scope || digest(v) !== f.version_digest) continue
        if (previous && (digest(previous) !== digest(v) || previous[scope] !== v[scope])) {
          revision.value++
          if (checkPublication) notify('数据版本已更新，正在刷新当前页面。')
        }
        versions.value = v
        filters.value = f.energy_types
        if (!filters.value.includes(energy.value)) energy.value = DEFAULT_ENERGY
        return
      }
      throw new Error('数据正在更新，版本和筛选条件暂未同步。请稍后重试。')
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

  function closeAuth() {
    destination.value = undefined
    authNotice.value = ''
    authOpen.value = false
  }

  function endRequests() {
    cancelSessionRequests()
    refreshing = undefined
    configRequest?.abort()
    configRequest = undefined
    toast.value = null
  }

  function reset() {
    endRequests()
    closeAuth()
    user.value = null
  }

  function expired() {
    if (!localStorage.getItem(TOKEN_KEY)) return
    localStorage.removeItem(TOKEN_KEY)
    reset()
    // 公开页仍可直接浏览，正在访问受限页时由页面守卫打开登录框。
    authNotice.value = '登录已过期或账号已停用，请重新登录。'
    notify(authNotice.value, 'error')
  }

  async function login(username: string, password: string) {
    const result = await post<{ user: User; token: string }>('/api/auth/login', { username, password })
    endRequests()
    localStorage.setItem(TOKEN_KEY, result.token)
    if (destination.value?.accountId && destination.value.accountId !== result.user.id)
      destination.value = undefined
    user.value = result.user
    authNotice.value = ''
    authOpen.value = !!result.user.must_change_password
    if (!authOpen.value) notify('已登录 · ' + result.user.username, 'success')
  }

  async function loginDemo(role: User['role']) {
    if (!showcase.value || user.value || localStorage.getItem(TOKEN_KEY))
      throw new Error('当前不能使用演示账号，请刷新后重试。')
    // 仅使用随项目公开的演示凭据。登录、停用、改密和权限检查均走常规认证。
    await login('demo_' + role, 'NEV@' + role.charAt(0).toUpperCase() + role.slice(1) + '26')
    if (signedIn.value) notify('已进入' + roleName[role] + '演示，停服前请导出报告。', 'success')
  }

  async function changePassword(current: string, next: string) {
    await post('/api/auth/change-password', { current_password: current, new_password: next })
    // 首次改密后仅同一账号重新登录时允许恢复原目标。
    const target =
      user.value?.must_change_password && destination.value
        ? { ...destination.value, accountId: user.value.id }
        : undefined
    localStorage.removeItem(TOKEN_KEY)
    reset()
    destination.value = target
    authNotice.value = '密码已修改，所有旧会话已退出。请用新密码重新登录。'
    authOpen.value = true
  }

  async function logout() {
    const token = localStorage.getItem(TOKEN_KEY)
    if (loggingOut.value || !token) return
    loggingOut.value = true
    let failed = false
    try {
      await post('/api/auth/logout')
    } catch {
      failed = true
    } finally {
      loggingOut.value = false
      if (token === localStorage.getItem(TOKEN_KEY)) {
        localStorage.removeItem(TOKEN_KEY)
        reset()
        if (failed) notify('服务端未确认注销，已清除本机凭据', 'error')
      }
    }
  }

  // 多个请求同时遇到权限变化，只核实一次身份。业务 403 保留原会话。
  function restore() {
    if (refreshing) return refreshing
    const token = localStorage.getItem(TOKEN_KEY)
    if (!token) return
    const pending = api<User>('/api/auth/me')
      .then((current) => {
        if (token !== localStorage.getItem(TOKEN_KEY)) return
        const previous = user.value
        if (
          previous?.id === current.id &&
          previous.role === current.role &&
          !!previous.must_change_password === !!current.must_change_password
        )
          return
        if (previous) endRequests()
        user.value = current
        authOpen.value = !!current.must_change_password
        if (previous) notify('权限已更新，当前角色为' + roleName[current.role])
      })
      .catch((e) => {
        if (token === localStorage.getItem(TOKEN_KEY)) notify(message(e), 'error')
      })
      .finally(() => {
        if (refreshing === pending) refreshing = undefined
      })
    refreshing = pending
    return pending
  }

  window.addEventListener('nev:unauthorized', expired)
  window.addEventListener('nev:forbidden', () => void restore())
  window.addEventListener('storage', (event) => {
    if (event.key === TOKEN_KEY || event.key === null) {
      reset()
      void restore()
    }
  })
  return {
    version,
    showcase,
    loginDemo,
    versions,
    revision,
    cutoff,
    energy,
    filters,
    user,
    admin,
    analyst,
    authOpen,
    authNotice,
    destination,
    closeAuth,
    signedIn,
    changePassword,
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
