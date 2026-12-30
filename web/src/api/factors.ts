type FactorKey = 'policy' | 'charging' | 'price' | 'attention' | 'combined'

export const factorNames: Record<FactorKey, string> = {
  policy: '政策变化',
  charging: '充电设施',
  price: '价格变化',
  attention: '消费者关注度',
  combined: '四项合用',
}

export interface FactorPath {
  origin: string
  months: string[]
  prediction: number[]
  features: Record<string, number>[]
  reason: string
}
interface Metrics {
  mae: number
  rmse: number
  wape: number | null
}
interface FactorResult {
  key: FactorKey
  folds: number
  points: number
  score: {
    baseline: Metrics
    augmented: Metrics
    average: Metrics
    wins: number
    mae_saved: number
    wape_saved: number | null
  } | null
  current: FactorPath
  common_score: FactorResult['score']
  windows: (FactorPath & { baseline: number[]; actual: number[]; average: number[] })[]
}
interface Signal {
  month: string
  value: number
  url: string
  available: string
}
export interface FactorStudy {
  cohort: {
    vehicles: number
    points: number
    origins: string[]
    baseline: number
    average: number
    rows: { key: FactorKey; wape: number; wins: number }[]
  } | null
  protocol: string
  reason: string
  definitions: Record<FactorKey, string>
  issues: Partial<Record<FactorKey, string>>
  at_origin: Record<string, Record<string, Signal | null>>
  events: { published: string; url: string; code: string; start: string; end: string; scope: string }[]
  results: FactorResult[]
}

// 链接只打开来源页面，不允许本地文件、自定义协议或携带身份信息的 URL。
export function reference(value: string) {
  try {
    const url = new URL(value)
    if (url.protocol === 'https:' && !url.username && !url.password && !url.port) return url.href
  } catch {
    return undefined
  }
}
