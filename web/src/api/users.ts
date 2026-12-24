import { computed, onScopeDispose, ref, watch } from 'vue'
import type { User } from '../stores/session'
import { query } from '.'
import { useLoad } from './view'

export interface Account extends User {
  is_active: boolean
  status_label: string
  role_description: string
  created_at: string
  last_login_at: string | null
  version: number
  must_change_password: boolean
}

export interface AccountList {
  items: Account[]
  roles: User['role'][]
  role_descriptions: Record<User['role'], string>
  summary: { total: number; active: number; inactive: number; active_admins: number }
  total: number
  page: number
  page_size: number
}

export interface AuditList {
  items: {
    id: number
    actor_username: string
    actor_id: number | null
    target_type: string
    target_id: string
    target_username: string | null
    action: string
    result: string
    detail: string | null
    created_at: string
  }[]
  total: number
  matched_total: number
  page: number
  page_size: number
}

// 两张管理列表都使用后端分页。改条件时立即撤销旧请求，再等待连续输入结束。
export function useAdminPage<T extends AccountList | AuditList>(
  path: string,
  conditions: () => Record<string, unknown>,
  size = 20,
) {
  const { data, loading, error, reset, load } = useLoad<T>()
  const page = ref(1)
  const pageSize = ref(size)
  const total = computed(() => {
    const result = data.value
    return result && 'matched_total' in result ? result.matched_total : (result?.total ?? 0)
  })
  let timer: number
  const pending = ref(false)
  function refresh() {
    window.clearTimeout(timer)
    pending.value = false
    return load(path + query({ ...conditions(), page: page.value, page_size: pageSize.value }), true)
  }
  function go(n: number) {
    page.value = n
    return refresh()
  }
  watch([conditions, pageSize], () => {
    reset()
    page.value = 1
    pending.value = true
    window.clearTimeout(timer)
    timer = window.setTimeout(refresh, 250)
  })
  watch(data, (result) => {
    if (result && !result.items.length && page.value > 1) {
      void go(Math.max(1, Math.ceil(total.value / pageSize.value)))
    }
  })
  onScopeDispose(() => window.clearTimeout(timer))
  void refresh()
  return {
    data,
    loading: computed(() => pending.value || loading.value),
    error,
    total,
    page,
    pageSize,
    go,
    refresh,
  }
}
