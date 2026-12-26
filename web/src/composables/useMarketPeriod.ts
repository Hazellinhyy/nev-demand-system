import { computed, type Ref } from 'vue'
import { useRoute } from 'vue-router'
import { presetStart } from '../api/market'
import { useSession } from '../stores/session'

export type MarketPreset = 'all' | '12' | '36' | 'custom'

interface MarketPeriod {
  preset: MarketPreset
  start: string
  end: string
  waiting: boolean
}

function month(value: unknown) {
  return typeof value === 'string' && /^\d{4}-(0[1-9]|1[0-2])$/.test(value) ? value : ''
}

// 只有显式选择“近 N 个月”才随版本倒推起月。详情页可临时切换区间，不改写来源榜单。
export function useMarketPeriod(override?: Ref<string>) {
  const route = useRoute()
  const session = useSession()
  return computed<MarketPeriod>(() => {
    const fromList = !override || override.value === 'selection'
    const range = fromList ? route.query.range : override.value
    const end = fromList ? month(route.query.end) : ''
    if (!end && (range === '12' || range === '36')) {
      return {
        preset: range,
        start: session.cutoff ? presetStart(range, [session.cutoff]) : '',
        end: '',
        // 配置失败时由外层提供重试，不能以旧版本起月或全部历史代替相对区间。
        waiting: !session.versions,
      }
    }
    const start = fromList ? month(route.query.start) : ''
    const preset = start || end || range === 'custom' ? 'custom' : 'all'
    return { preset, start, end, waiting: false }
  })
}
