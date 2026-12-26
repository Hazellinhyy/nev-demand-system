import { calendarMonths } from '../api/vehicle'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter, type LocationQueryRaw } from 'vue-router'
import { query } from '../api'
import { presetStart, rangePreset, type MarketOverview } from '../api/market'
import { useLoad } from '../api/view'
import { useSession } from '../stores/session'

// 总览与分析复用筛选、口径和观测序列。路由只记录已应用的条件，输入中的关键字不参与统计。
export function useMarket(listQuery?: () => LocationQueryRaw) {
  const route = useRoute()
  const router = useRouter()
  const path = route.path
  const session = useSession()
  const { data, loading, error, load, reset } = useLoad<MarketOverview>()
  const start = ref('')
  const end = ref('')
  const maker = ref('')
  const vehicle = ref('')
  const months = ref<string[]>([])
  const makers = ref<string[]>([])
  // 保留相对区间的含义。换版时先读取该版本截止月，自定义起止月份则始终原样保留。
  const relative = computed(() => {
    const { range, end } = route.query
    return !end && (range === '12' || range === '36') ? range : ''
  })
  const cutoff = computed(() => (relative.value ? session.cutoff : null))
  // 配置失败时由外层提供重试。此时仍不能用空起月或链接里旧版本的起月请求统计。
  const waiting = computed(() => !!relative.value && !session.versions)
  const filters = computed(() => ({
    start: start.value,
    end: end.value,
    maker: maker.value,
    vehicle: vehicle.value,
    energy_type: session.energy,
  }))
  const scope = computed(() => data.value?.scope)
  const monthly = computed(() => data.value?.monthly ?? [])
  const distribution = computed(() => ({
    labels: (data.value?.energy ?? []).map((item) => item.energy_type),
    sales: (data.value?.energy ?? []).map((item) => item.sales),
    vehicles: (data.value?.energy ?? []).map((item) => item.vehicles),
  }))

  // 按自然月排列，缺月断线。月均值和统计表仍仅使用实际观测。
  const trend = computed(() => {
    const points = new Map(monthly.value.map((p) => [p.month, p.sales]))
    const labels = calendarMonths(monthly.value)
    return {
      labels,
      series: [
        {
          name: scope.value?.vehicle || scope.value?.maker || '销量合计',
          values: labels.map((m) => points.get(m) ?? null),
        },
      ],
    }
  })

  function refresh() {
    if (waiting.value) return reset()
    return load('/api/market/overview' + query(filters.value))
  }
  // 请求期间保留筛选选项，清空旧统计，防止切换条件时下拉框闪空或旧值被误读。
  watch(data, (result) => {
    if (result) {
      months.value = result.meta.available_months
      makers.value = result.meta.makers
    }
  })
  function appliedQuery() {
    const dates = months.value.length ? months.value : session.cutoff ? [session.cutoff] : []
    const range = rangePreset(start.value, end.value, dates)
    return {
      range: range === '12' || range === '36' ? range : undefined,
      start: start.value || undefined,
      end: end.value || undefined,
      maker: maker.value || undefined,
      vehicle: vehicle.value || undefined,
    }
  }
  watch(
    [() => route.query, cutoff],
    ([params, latest]) => {
      if (route.path !== path) return
      const month = (s: unknown) => (typeof s === 'string' && /^\d{4}-(0[1-9]|1[0-2])$/.test(s) ? s : '')
      start.value = latest ? presetStart(relative.value, [latest]) : month(params.start)
      end.value = month(params.end)
      maker.value = typeof params.maker === 'string' ? params.maker.trim().slice(0, 120) : ''
      vehicle.value = typeof params.vehicle === 'string' ? params.vehicle.trim().slice(0, 100) : ''
    },
    { immediate: true },
  )
  // 同一次操作可能同时重置筛选和榜单页码，仅写一次 URL，避免后一次导航覆盖前一次。
  watch([start, end, maker, vehicle, () => listQuery?.()], () => {
    if (!waiting.value && route.path === path)
      void router.replace({ path, query: { ...route.query, ...appliedQuery(), ...listQuery?.() } })
  })
  watch(
    [filters, waiting],
    () => {
      if (route.path === path) void refresh()
    },
    { immediate: true },
  )
  return {
    data,
    waiting,
    loading: computed(() => (waiting.value && !session.configError) || loading.value),
    error,
    refresh,
    filters,
    appliedQuery,
    start,
    end,
    maker,
    vehicle,
    months,
    makers,
    scope,
    monthly,
    distribution,
    trend,
  }
}
