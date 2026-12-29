import { api } from '.'
import { useLoad } from './view'
import { onMounted, onScopeDispose } from 'vue'

type CheckStatus = 'idle' | 'checking' | 'updated' | 'current' | 'error' | 'pending'

export interface ChargingMonth {
  month: string
  published: string
  total: number
  public: number
  private: number
  url: string
}

interface Freshness {
  enabled: boolean
  hours: number
  mode: 'auto' | 'online' | 'offline'
  next_check: string | null
  sales: {
    month: string | null
    checked_at: string | null
    target: string | null
    status: CheckStatus | 'unpublished'
  }
  charging: {
    checked_at: string | null
    status: CheckStatus
    items: ChargingMonth[]
  }
}

// 这里只读后台任务状态。页面轮询不能触发采集，也不以浏览器的请求时间替代后台检查时间。
export function useFreshness() {
  const { data, loading, error, load } = useLoad<Freshness>()
  function refresh() {
    if (document.hidden || loading.value) return
    return load(
      (signal) =>
        api<Freshness>('/api/market/freshness', {
          cache: 'no-store',
          signal: AbortSignal.any([signal, AbortSignal.timeout(12000)]),
        }),
      true,
    )
  }
  let timer: number
  function trackVisibility() {
    window.clearInterval(timer)
    if (document.hidden) return
    void refresh()
    timer = window.setInterval(refresh, 45000)
  }
  onMounted(() => {
    document.addEventListener('visibilitychange', trackVisibility)
    trackVisibility()
  })
  onScopeDispose(() => {
    window.clearInterval(timer)
    document.removeEventListener('visibilitychange', trackVisibility)
  })
  return { data, loading, error, refresh }
}

export function sourceLink(url: string) {
  try {
    const source = new URL(url)
    if (
      source.protocol === 'https:' &&
      !source.username &&
      !source.password &&
      !source.port &&
      (source.hostname === 'nea.gov.cn' || source.hostname.endsWith('.nea.gov.cn'))
    )
      return source.href
  } catch {
    // 无法识别来源时仍保留已核验数值和发布日期。
  }
}

// 按自然月补齐横轴，未发布的月份保留断点。数值沿用原文的万枪单位。
export function chargingTrend(items: ChargingMonth[]) {
  const observed = new Map(items.map((row) => [row.month, row]))
  const labels: string[] = []
  if (items.length) {
    const cursor = new Date(items[0].month + '-01T00:00:00Z')
    const last = new Date(items[items.length - 1].month + '-01T00:00:00Z')
    while (cursor <= last) {
      labels.push(cursor.toISOString().slice(0, 7))
      cursor.setUTCMonth(cursor.getUTCMonth() + 1)
    }
  }
  const points = (key: 'total' | 'public' | 'private') =>
    labels.map((month) => observed.get(month)?.[key] ?? null)
  return {
    labels,
    series: [
      { name: '全国存量', values: points('total') },
      { name: '公共', values: points('public') },
      { name: '私人', values: points('private') },
    ],
  }
}
