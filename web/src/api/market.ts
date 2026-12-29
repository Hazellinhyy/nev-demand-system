import type { QualityBlocks } from './quality'
import { query } from '.'
import { useLoad } from './view'

export interface Versions {
  showcase?: boolean
  baseline_digest: string
  extended_digest: string
  baseline: string | null
  extended: string | null
  approved_specs: number
  spec_revision: string
}

interface Vehicle {
  vehicle: string
  maker: string
  energy_type: string
  ambiguous: boolean
  vehicle_id?: string | null
}

export interface Candidate extends Vehicle {
  latest_month: string
  total_sales: number
  latest_sales: number
}

// 市场分析与预测共用候选查询，取消句柄归各自的视图所有。
export function useVehicleSearch(energy: string) {
  const { load, ...state } = useLoad<{ items: Candidate[] }>()
  let lastQuery = ''
  function search(term = '') {
    const url = '/api/vehicles' + query({ energy_type: energy, q: term.trim(), limit: 120 })
    if (state.loading.value && lastQuery === url) return
    lastQuery = url
    return load(url)
  }
  return { ...state, search }
}

export interface MarketScope {
  start: string | null
  end: string | null
  maker: string | null
  vehicle: string | null
  energy_type: string | null
  vehicle_ambiguous: boolean
  rows: number
  months: number
  start_month: string | null
  end_month: string | null
}

export interface RankItem {
  rank: number | null
  name: string
  maker: string | null
  energy_type: string | null
  vehicle_id: string | null
  ambiguous: boolean | null
  price_range?: string | null
  sales: number
  share: number | null
  months: number
  vehicles: number | null
  latest_month: string | null
  latest_sales: number | null
  last_observation: string
  last_observed_sales: number
  mom: number | null
  yoy: number | null
}

export interface MonthlyPoint {
  month: string
  sales: number
  mom: number | null
  yoy: number | null
}

export type Comparison = 'yoy' | 'mom'

interface SalesChange {
  sales: number | null
  base_sales: number | null
  delta: number | null
  growth_pct: number | null
}

export interface GrowthBreakdown extends SalesChange {
  comparison: Comparison
  month: string
  base_month: string
  items: (SalesChange & {
    energy_type: string
    share_pct: number | null
    base_share_pct: number | null
    share_change_pp: number | null
    contribution_pp: number | null
  })[]
}

export interface MarketGrowth extends GrowthBreakdown {
  matched: { count: number; changed_count: number; breakdown: GrowthBreakdown } | null
}

export interface MarketMeta {
  version: string
  version_key: string
  version_digest: string
  cutoff: string | null
  updated_at: string | null
  available_months: string[]
  makers: string[]
  definitions: Record<string, string>
}

export interface MarketOverview {
  scope: MarketScope
  kpis: {
    total_sales: number
    latest_month: string | null
    latest_sales: number
    vehicle_count: number
    maker_count: number
    mom: number | null
    yoy: number | null
  }
  monthly: MonthlyPoint[]
  growth: Partial<Record<Comparison, MarketGrowth>>
  energy: { energy_type: string; sales: number; vehicles: number; share: number | null }[]
  top_vehicles: RankItem[]
  top_makers: RankItem[]
  meta: MarketMeta
  profile: {
    all_sales_rows: number
    all_sales_start: string | null
    all_sales_end: string | null
    spec_rows: number
    all_sales_volume: number
    all_energy_matched_rows: number
    all_energy_match_rate: number | null
    all_energy_matched_sales: number
    all_energy_weighted_rate: number | null
    nev_rows: number
    energy_unmatched_rows: number
    pending_verify_rows: number
    energy_unknown_rows: number
  }
}

export interface Ranking {
  scope: MarketScope
  dim: 'vehicle' | 'maker' | 'brand'
  q: string
  sort: string
  order: 'asc' | 'desc'
  page: number
  page_size: number
  pages: number
  total: number
  items: RankItem[]
  meta: MarketMeta
}

// 「近 N 个月」以真实截止月倒推，缺月不会让预设区间向前多算。
export function presetStart(preset: string, months: string[]) {
  const latest = months.at(-1)
  if (!latest || !['12', '36'].includes(preset)) return ''
  const date = new Date(latest + '-01T00:00:00Z')
  date.setUTCMonth(date.getUTCMonth() + 1 - Number(preset))
  return date.toISOString().slice(0, 7)
}

export interface DataQuality extends QualityBlocks {
  sales_rows: number
  sales_start: string | null
  sales_end: string | null
  sales_months: number
  sales_vehicles: number
  sales_makers: number
  spec_rows: number
  spec_columns_loaded: number
  energy_matched_rows: number
  energy_match_rate: number | null
  energy_unknown_rows: number
  multi_rank_groups: number
  completeness_rate?: number | null
  missing_cells?: number
  energy_unmatched_rows?: number
  pending_verify_rows?: number
  identity_conflict_count?: number
  isolated_snapshot_count?: number
  spec_validation_pass_rate?: number | null
  warnings: string[]
  version_diff: {
    baseline_cutoff: string | null
    extended_cutoff: string | null
    baseline_rows: number
    extended_rows: number
    added_rows: number
    deleted_rows: number
    revised_rows: number
    rank_changed_rows: number
    added_months: string[]
    may_2026_reconciled_cells: number | null
    may_2026_reconciled_rows: number | null
    historical_scope: string
    history_53_groups_reconciled: number | null
    high_45_outliers_reconciled: number | null
    approved_incremental_specs: number
    isolated_incremental_specs: number
  }
  provenance: {
    version_digest: string
    active_version: string
    cutoff_month: string | null
    spec_revision: string
    sales_source_file: string
    sales_source_sha256: string
    specs_source_file: string
    specs_source_sha256: string
  }
  metric_definitions?: { metric: string; field_source: string; formula: string }[]
}

export const fieldLabels = {
  month: '月份',
  rank: '排名',
  vehicle: '车系',
  sales: '销量',
  maker: '厂商',
  price_range: '报价',
}
