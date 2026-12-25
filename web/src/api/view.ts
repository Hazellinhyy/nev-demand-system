import { onScopeDispose, ref, shallowRef } from 'vue'
import { api, message } from '.'

export const fmt = (n: number | null | undefined, digits = 3) =>
  n == null || !Number.isFinite(n) ? '—' : n.toLocaleString('zh-CN', { maximumFractionDigits: digits })
export const pct = (n: number | null | undefined) => (n == null ? '—' : fmt(n) + '%')
// 份额接口保留两位小数，正销量被舍入到零时避免误读为零销量。
export const marketShare = (share: number | null, sales: number) =>
  share === 0 && sales > 0 ? '＜0.01%' : pct(share)
// 环比、同比等带正负号的变化率；没有可比较的月份时显示为占位符而不是 0%。
export const signed = (n: number | null | undefined, digits = 2) =>
  n == null || !Number.isFinite(n) ? '—' : (n > 0 ? '+' : '') + fmt(n, digits) + '%'
export function size(n?: number | null) {
  if (n == null) return '未采集'
  if (!n) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  const i = Math.min(units.length - 1, Math.floor(Math.log(n) / Math.log(1024)))
  return fmt(n / 1024 ** i, 2) + ' ' + units[i]
}
export function dateTime(value?: string | null) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.valueOf())) return value
  return date.toLocaleString('sv-SE', { timeZone: 'Asia/Shanghai' })
}

// 每个视图请求保留自己的取消句柄，切页或改变筛选时丢弃迟到的结果。
export function useLoad<T>() {
  const data = shallowRef<T>()
  const loading = ref(false)
  const error = ref('')
  let current: AbortController | undefined
  let disposed = false
  function reset() {
    current?.abort()
    loading.value = false
    data.value = undefined
    error.value = ''
  }
  async function load(source: string | ((signal: AbortSignal) => Promise<T>), retain = false) {
    if (disposed) return
    current?.abort()
    const { signal } = (current = new AbortController())
    if (!retain) data.value = undefined
    error.value = ''
    loading.value = true
    try {
      const result = typeof source === 'string' ? await api<T>(source, { signal }) : await source(signal)
      if (!signal.aborted) data.value = result
    } catch (e) {
      if (!signal.aborted) error.value = message(e)
    } finally {
      if (!signal.aborted) loading.value = false
    }
  }
  onScopeDispose(() => {
    disposed = true
    reset()
  })
  return { data, loading, error, reset, load }
}

export function useAction() {
  const busy = ref(false)
  const problem = ref('')
  // 已提交的写操作可以由服务器完成。离开页面后不再触发后续跳转或全局通知。
  const action = new AbortController()
  const { signal } = action
  onScopeDispose(() => action.abort())
  async function perform(fn: (signal: AbortSignal) => Promise<unknown>) {
    if (busy.value || signal.aborted) return
    busy.value = true
    problem.value = ''
    try {
      await fn(signal)
    } catch (e) {
      problem.value = message(e)
    } finally {
      busy.value = false
    }
  }
  return { busy, problem, perform }
}
