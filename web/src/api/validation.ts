export const methods = [
  ['selected', '滚动选模'],
  ['average', '三个月移动平均'],
  ['seasonal', '去年同期'],
] as const
export type Method = (typeof methods)[number][0]
export type Scoring = {
  mae: number
  rmse: number
  mape: number | null
  smape: number
  wape?: number | null
}
export type Scores = Record<Method, Scoring>
export interface Evaluation {
  algorithm: string | null
  reason: string
  actual: (number | null)[]
  predictions: Partial<Record<Method, number[]>>
  metrics: Partial<Scores> | null
  train_end: string | null
  folds: number
}
export interface Holdout extends Evaluation {
  months: string[]
}
export type StudyRow = Evaluation & {
  vehicle: string
  maker: string
  train_start: string
  status: 'paired' | 'unmatched' | 'unavailable'
}
type Count = { win: number; tie: number; loss: number }
export interface Study {
  cutoff: string
  test_months: string[]
  rejected: Record<string, number>
  summary: {
    counts: Record<StudyRow['status'], number>
    n_points: number
    pooled: Scores
    by_vehicle_mae: { seasonal: Count; average: Count }
  }
  records: StudyRow[]
}
