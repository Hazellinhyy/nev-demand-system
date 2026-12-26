import { computed, onScopeDispose, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { query } from '../api'
import { useLoad } from '../api/view'
import { useVehicleSearch } from '../api/market'
import { useSession } from '../stores/session'

export interface VehicleHistory {
  vehicle: string
  maker: string
  energy_type: string
  history_months: number
  history_labels: string[]
  history_values: number[]
  mode: string
  stale: boolean
  last_observation: string
  as_of: string
  date_note: string
  version: string
  version_key: string
  version_digest: string
}

export const horizons = [1, 3, 6, 12]

// 预测与比较都按完整车系名查询。输入关键词时只查候选，避免对半截名称请求历史或拟合模型。
export function useForecastVehicle() {
  const route = useRoute()
  const path = route.path
  const session = useSession()
  const options = useVehicleSearch(session.energy)
  const routeVehicle = () => (typeof route.query.vehicle === 'string' ? route.query.vehicle.trim() : '')
  const routeHorizon = () => {
    const n = Number(route.query.horizon)
    return horizons.includes(n) ? n : 6
  }
  const vehicle = ref(routeVehicle() || 'Model Y')
  const horizon = ref(routeHorizon())
  const candidates = computed(() => options.data.value?.items ?? [])
  const suggestions = computed(() => candidates.value.slice(0, 6))
  const selected = computed(() => candidates.value.find((v) => v.vehicle === vehicle.value.trim()))
  const ready = computed(() => !!selected.value && !selected.value.ambiguous)
  const hint = computed(() => {
    if (!options.data.value) return ''
    if (!candidates.value.length) return '没有匹配的车型，请更换关键词或能源类型。'
    if (selected.value?.ambiguous) return '有同名车系，请缩小能源范围或选择其他车型。'
    if (!ready.value) return '请从候选中选择完整的车型名称。'
    return ''
  })

  const history = useLoad<VehicleHistory>()
  function loadHistory() {
    if (!ready.value) return history.reset()
    return history.load(
      '/api/forecast/history' + query({ vehicle: vehicle.value.trim(), energy_type: session.energy }),
    )
  }

  watch([ready, vehicle], loadHistory, { immediate: true })

  let timer: number
  async function search(useDefault = false) {
    const name = vehicle.value.trim()
    await options.search(useDefault ? '' : name)
    // 只有系统默认值可替换，链接指定的车型不随能源范围静默切换。
    if (useDefault && vehicle.value.trim() === name && !routeVehicle() && !ready.value) {
      const first =
        candidates.value.find((v) => !v.ambiguous && v.latest_month === session.cutoff) ??
        candidates.value.find((v) => !v.ambiguous)
      if (first) vehicle.value = first.vehicle
    }
  }
  watch(
    () => route.query,
    () => {
      if (route.path !== path) return
      vehicle.value = routeVehicle() || 'Model Y'
      horizon.value = routeHorizon()
    },
  )
  watch(
    vehicle,
    () => {
      window.clearTimeout(timer)
      if (selected.value) return
      options.reset()
      timer = window.setTimeout(() => void search(), 250)
    },
    { flush: 'sync' },
  )
  onScopeDispose(() => window.clearTimeout(timer))
  void search(!routeVehicle())
  return {
    vehicle,
    horizon,
    candidates,
    suggestions,
    historyData: history.data,
    historyLoading: history.loading,
    historyError: history.error,
    loadHistory,
    hint,
    search,
    searching: options.loading,
    searchError: options.error,
  }
}
