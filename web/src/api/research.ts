type Value = number | null
type Totals = { nev?: Value; auto?: Value; calculated_share?: Value }

export interface Month {
  month: string
  available: string
  assumed_date: boolean
  issues: string[]
  verified: boolean
  industry: Totals
  wholesale: Totals
  battery: { total?: Value; lfp?: Value; ncm?: Value; residual?: Value }
  structure: Record<string, Value>
  capacity: Record<string, Value>
  sources: Record<
    string,
    {
      sheet?: string
      row?: number
      published?: string
      urls: string[]
      scope?: string
      status?: string
    }[]
  >
}

interface Workbook {
  key: string
  name: string
  sheets: string[]
  builtin: boolean
  count: number
  time_range: string
  cutoff: string
}

interface SalesBook extends Workbook {
  kind: 'rolling'
  vehicle: string
  maker: string
  forecasts: number
  matched: number
  conflicts: number
  features: { row: number; month: string; description: string; url: string | null; note: string }[]
  checks: {
    month: string
    row: number
    teacher: Value
    project: Value
    external: Value
    year_total: Value
    reconstructed: Value
    published: string | null
    source: string | null
    status: string
  }[]
}

interface BatteryBook extends Workbook {
  kind: 'battery'
  gaps: number
  verified: number
  full_structure: number
  months: Month[]
  cutoffs: string[]
}

export interface Overview {
  books: (SalesBook | BatteryBook)[]
  methods: string[]
  digest: string
  releases: { id: number; created: string; actor: string }[]
  supplement_count: number
  version: string
  checked: string
}

export interface Score {
  name: string
  count?: number
  horizon?: number
  composite?: Value
  mae?: Value
  rmse?: Value
  smape?: Value
  wape?: Value
  mase?: Value
  bias?: Value
  // 教师工作簿保留原始列名。
  MAE?: Value
  RMSE?: Value
  sMAPE?: Value
  WAPE?: Value
  MASE_seasonal?: Value
  ME_Bias?: Value
}

interface SeriesPoint {
  month: string
  future: boolean
  actual: Value
  forecast?: Value
  stage_one?: Value
  stage_two?: Value
  teacher_one?: Value
  teacher_two?: Value
  source?: string
  passenger_gwh?: Value
  basis?: string | null
}

interface VehicleRange {
  vehicle: string
  month: string
  sales: Value
  low: Value
  high: Value
  configs: { row: number; name: string; energy: string; start: string; kwh: number }[]
}

export interface Result {
  id: number | null
  as_of: string
  protocol: string
  parameters: { capacity_basis?: string | null }
  series: SeriesPoint[]
  scores: Score[]
  later: Score[]
  vehicles?: VehicleRange[]
  details: {
    origin: string
    horizon: number
    step: number
    month: string
    actual: number
    [column: string]: string | number
  }[]
  events?: { available: string; kind: string; value: number; url: string | null }[]
  reference?: Score[]
}

export interface Release {
  message: string
  release_id: number
}
