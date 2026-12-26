import type { VehicleHistory } from '../composables/useForecastVehicle'
interface Metrics {
  mae: number
  rmse: number
  mape: number | null
  smape?: number | null
  test_months: number
  train_months?: number
  validation_model: string
}
interface Calibration {
  origin: string
  peers: number
  factors: number[]
  sample_digest: string
}
export interface Prediction extends Omit<VehicleHistory, 'history_months'> {
  peer_inputs?: { fit: Calibration; validation: Calibration | null } | null
  model: string
  algorithm: string | null
  observations: Record<string, string | number | null>[]
  spec_revision: string
  source_digest: string
  version_digest: string
  note: string
  metrics?: Metrics
  forecast_labels: string[]
  forecast_values: number[]
}
export function predictionSeries(d: Prediction) {
  const count = d.history_values.length
  return {
    labels: [...d.history_labels, ...d.forecast_labels],
    series: [
      { name: '实际销量', values: d.history_values },
      {
        name: '预测销量（统计估计）',
        values: [...Array(count - 1).fill(null), d.history_values[count - 1], ...d.forecast_values],
        dash: true,
        anchor: count - 1,
        color: '#c2701a',
      },
    ],
  }
}
