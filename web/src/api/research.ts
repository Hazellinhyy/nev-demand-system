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
  archive_id?: number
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
  version_key: string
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
  // 对照指标沿用原始列名。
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

// 旧实验保留保存时的字段和指标，仅在展示时转换为业务名称。
const terms: Record<string, string> = {
  教师阶段一: '对照销量预测',
  教师阶段二: '对照修正预测',
  旧基准: '基准模型',
  '阶段一 · 销量回归': '销量回归',
  '阶段二 · 特征修正': '特征修正',
  项目实绩: '市场实绩',
  price_level_median_wan: '价格中位数（万元）',
  attention_score: '关注度',
  review_signal: '评价信号',
  launch_refit_event: '上市或改款',
  policy: '政策',
}
export const researchLabel = (value: string) => terms[value] ?? value
