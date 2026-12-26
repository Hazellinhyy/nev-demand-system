import type { MarketMeta, MarketScope, MonthlyPoint, RankItem } from './market'

export interface VehicleDetail {
  vehicle: string
  maker: string
  brand: string
  brand_source: string
  energy_type: string
  vehicle_id: string | null
  ambiguous: boolean
  price_range: string | null
  price_month: string | null
  market_start: string
  market_end: string
  scope: MarketScope
  meta: MarketMeta
  kpis: {
    total_sales: number
    latest_month: string
    latest_sales: number
    mom: number | null
    yoy: number | null
    share: number | null
    rank: number
    market_sales: number
    market_vehicles: number
  }
  monthly: (MonthlyPoint & {
    share: number | null
    rank: number
    market_sales: number
    price_range: string | null
  })[]
}

export function vehicleLink(
  item: RankItem,
  range: { start?: string; end?: string; range?: string; maker?: string; vehicle?: string },
  energy: string,
  list?: { q?: string; sort?: string; order?: string; view?: string; page?: string; page_size?: string },
) {
  return {
    path: '/vehicle',
    query: {
      // 原榜单范围与点击的具体车型身份可能不同，返回时不能把明细厂商当作榜单筛选。
      ...list,
      scope_maker: range.maker,
      scope_vehicle: range.vehicle,
      vehicle: item.name,
      maker: item.maker || undefined,
      variant: item.energy_type || undefined,
      vehicle_id: item.ambiguous ? (item.vehicle_id ?? '') : undefined,
      start: range.start,
      end: range.end,
      range: range.range,
      energy,
    },
  }
}

// 非连续月份显示断点，不用零销量代替缺失观测。
export function calendarMonths(points: MonthlyPoint[]) {
  const labels: string[] = []
  if (!points.length) return labels
  const d = new Date(points[0].month + '-01T00:00:00Z')
  const end = points[points.length - 1].month
  for (let m = points[0].month; m <= end; m = d.toISOString().slice(0, 7)) {
    labels.push(m)
    d.setUTCMonth(d.getUTCMonth() + 1)
  }
  return labels
}
