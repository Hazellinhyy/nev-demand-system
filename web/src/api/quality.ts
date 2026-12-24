export type CoreField = 'month' | 'rank' | 'vehicle' | 'sales' | 'maker' | 'price_range'
export type IssueKind =
  | 'unclassified'
  | 'unmatched'
  | 'pending'
  | 'unknown'
  | 'missing'
  | 'multi_rank'
  | 'volatility'
  | 'gap'
  | 'ambiguous'
export type ReasonCode = 'early' | 'no_evidence' | 'multiple' | 'unknown' | 'unspecified'

interface ReasonCount {
  code: ReasonCode
  label: string
  rows: number
}

export interface EnergyCounts {
  total_sales: number
  matched_sales: number
  weighted_rate: number | null
  total_cells: number
  missing_cells: number
  missing_rate: number | null
  total_rows: number
  matched_rows: number
  unmatched_rows: number
  pending_rows: number
  unknown_rows: number
  unclassified_rows: number
  nev_rows: number
  match_rate: number | null
  reasons: ReasonCount[]
}

interface ImportStage {
  name: string
  source: string
  input_rows: number
  output_rows: number
  dropped_rows: number
  missing_by_field: Record<CoreField, number>
  invalid_month_rows: number
  invalid_sales_rows: number
  invalid_vehicle_rows: number
  maker_filled_rows: number
}

interface Completeness {
  total_cells: number
  nonempty_cells: number
  missing_cells: number
  completeness_rate: number | null
}

// 格数保留原值，避免少量缺失被两位小数的取整结果掩盖。
export function fieldCompleteness(data: Completeness | null) {
  if (data?.completeness_rate == null) return '未评估'
  if (data.completeness_rate === 100 && data.missing_cells > 0) return '>99.99%'
  if (data.completeness_rate === 0 && data.nonempty_cells > 0) return '<0.01%'
  return data.completeness_rate + '%'
}

export interface QualityBlocks {
  specs_origin: string
  raw_fields: Completeness | null
  continuity: { observed_months: number; expected_months: number; rate: number | null }
  anomalies: {
    kind: IssueKind
    label: string
    rows: number
    sales: number
    impact: string
    rule: string
    groups: number | null
  }[]
  usability: {
    total_series: number
    nev_series: number
    ambiguous_series: number
    unique_series: number
    short_series: number
    stale_series: number
    forecast_series: number
    compare_series: number
    backtest_only_series: number
    unclassified_rows: number
  }
  read_at: string
  last_update_at: string | null
  last_update_failed: boolean
  coverage: EnergyCounts & {
    monthly: (EnergyCounts & { month: string })[]
    missing_months: string[]
    top_vehicles: { vehicle: string; maker: string; rows: number }[]
  }
  field_quality: Completeness & {
    missing_rows: number
    missing_by_field: Record<CoreField, number>
    placeholder_maker_rows: number
  }
  ingestion: { stages: ImportStage[]; unavailable: string[] }
  live_validation: {
    active_spec_count: number
    issue_spec_count: number
    evaluated_spec_count: number
    pass_rate: number | null
    isolated_sales_snapshots: number
    isolated_spec_pages: number
    scope: string
  }
  history: {
    applicable: boolean
    may_checked_rows: number | null
  }
}

export interface IssueRow {
  month: string
  maker: string
  vehicle: string
  vehicle_id: string | null
  rank: number | null
  sales: number | null
  energy_type: string
  reason_code: ReasonCode | null
  reason: string
  issue_note: string
  evidence: string
  included_in_nev: boolean
  missing_fields: CoreField[]
}

export interface IssuesResponse {
  version_key: string
  version_digest: string
  kind: IssueKind
  month: string | null
  maker: string
  q: string
  total: number
  page: number
  page_size: number
  items: (IssueRow & { members: IssueRow[] })[]
}
