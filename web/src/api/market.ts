import type { QualityBlocks } from './quality'
import { query } from '.'
import { useLoad } from './view'

export interface Versions {
  baseline: string | null
  extended: string | null
  approved_specs: number
  spec_revision: string
}

export interface Vehicle {
  vehicle: string
  maker: string
  energy_type: string
  ambiguous: boolean
  vehicle_id?: string | null
}

interface Candidate extends Vehicle {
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
