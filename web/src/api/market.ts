import { query } from '.'
import { useLoad } from './view'

export interface Versions {
  baseline: string
  extended: string
  approved_specs: number
  spec_revision: string
}

export interface Vehicle {
  vehicle: string
  maker: string
  energy_type: string
}

interface Candidate extends Vehicle {
  latest_month: string
  total_sales: number
  latest_sales: number
}

// 市场分析与预测共用候选查询，取消句柄归各自的视图所有。
export function useVehicleSearch(energy: string) {
  const { load, ...state } = useLoad<{ items: Candidate[] }>()
  function search(term = '') {
    return load('/api/vehicles' + query({ energy_type: energy, q: term.trim(), limit: 120 }))
  }
  return { ...state, search }
}

export interface DataQuality {
  sales_rows: number; sales_start: string; sales_end: string; sales_months: number
  sales_vehicles: number; sales_makers: number; spec_rows: number; spec_columns_loaded: number
  energy_matched_rows: number; energy_match_rate: number; multi_rank_groups: number
  completeness_rate?: number; missing_cells?: number; energy_unmatched_rows?: number
  pending_verify_rows?: number; identity_conflict_count?: number; isolated_snapshot_count?: number
  spec_validation_pass_rate?: number; warnings: string[]
  version_diff?: {
    baseline_cutoff: string; extended_cutoff: string; baseline_rows: number; extended_rows: number
    added_rows: number; deleted_rows: number; added_months: string[]
    may_2026_reconciled_cells: number; history_53_groups_reconciled: number
    high_45_outliers_reconciled: number; approved_incremental_specs: number; isolated_incremental_specs: number
  }
  provenance?: {
    active_version: string; cutoff_month: string; spec_revision: string
    sales_source_file: string; sales_source_sha256: string; specs_source_file: string; specs_source_sha256: string
  }
  metric_definitions?: { metric: string; field_source: string; formula: string }[]
}
