export const reviewKinds = {
  all: '全部补证类别',
  direct: '同名同厂',
  alias: '限定别名',
  group: '仅判定非新能源',
  pending: '仍待核验',
}

export type ReviewFilter = keyof typeof reviewKinds
export type ReviewTotals = {
  rows: number
  sales: number
  matched: number
  direct: number
  alias: number
  group: number
  pending: number
  nev_sales: number
  direct_nev_sales: number
  alias_nev_sales: number
  matched_rate: number | null
  direct_rate: number | null
  alias_rate: number | null
  direction_rate: number | null
}

export type EnergyReview = {
  version_key: string
  version_digest: string
  review_digest: string
  sources: Record<string, string>
  summary: ReviewTotals
  gaps: { key: string; label: string; rows: number; sales: number }[]
  monthly: (ReviewTotals & { month: string })[]
  total: number
  page: number
  page_size: number
  items: {
    month: string
    vehicle: string
    maker: string
    vehicle_id: string
    rank: number
    sales: number
    energy_type: string
    kind: Exclude<ReviewFilter, 'all'>
    proposed: string | null
    evidence: string
    gap: string
    trace: string
  }[]
}
