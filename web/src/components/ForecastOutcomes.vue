<script setup lang="ts">
import { versionTitle } from '../api/terms'
import { fmt, pct, useLoad } from '../api/view'
import { useSession } from '../stores/session'
import Feedback from './Feedback.vue'

interface Outcomes {
  run_id: number
  version: string
  version_digest: string
  forecast_digest: string
  cutoff: string
  energy_type: string
  paired: number
  points: {
    month: string
    predicted: number
    actual: number | null
    error: number | null
    status: string
  }[]
  metrics: { mae: number; rmse: number; mape: number | null; smape: number } | null
  note: string
}

const props = defineProps<{ runId: number }>()
const session = useSession()
const { data, loading, error, load } = useLoad<Outcomes>()
const check = () => load(`/api/forecast-runs/${props.runId}/outcomes`)
</script>

<template>
  <section class="stack outcomes" aria-labelledby="outcomeHeading">
    <header class="section-head">
      <h3 id="outcomeHeading">预测期实绩复核</h3>
      <div class="toolbar">
        <label
          >实绩复核版本
          <select id="outcomeVersion" v-model="session.version">
            <option v-for="key in ['baseline', 'extended']" :key="key" :value="key">
              {{ versionTitle(key) }}
            </option>
          </select>
        </label>
        <button id="checkOutcomes" type="button" :disabled="loading" @click="check">
          {{ data ? '重新核对' : '核对后续实绩' }}
        </button>
      </div>
    </header>
    <p class="muted">
      按原报告的车系、厂商和能源范围，从{{ versionTitle(session.version) }}查询预测月份的实际销量。
      选择会同步切换市场版本，切换后请点击「核对后续实绩」。原报告和历史留出验证结果保持不变。
    </p>
    <Feedback :loading="loading" :error="error" label="正在核对逐月销量…" :on-retry="check" />
    <template v-if="data">
      <div class="toolbar" role="status">
        <strong>已配对 {{ data.paired }} / {{ data.points.length }} 个月</strong>
        <span>{{ data.version }} · 截至 {{ data.cutoff }} · {{ data.energy_type || '能源不限' }}</span>
      </div>
      <p class="notice">{{ data.note }}</p>
      <dl v-if="data.metrics" class="facts" aria-label="已配对月份的事后误差">
        <div>
          <dt>MAE（辆）</dt>
          <dd>{{ fmt(data.metrics.mae) }}</dd>
        </div>
        <div>
          <dt>RMSE（辆）</dt>
          <dd>{{ fmt(data.metrics.rmse) }}</dd>
        </div>
        <div>
          <dt>MAPE</dt>
          <dd>{{ pct(data.metrics.mape) }}</dd>
        </div>
        <div>
          <dt>sMAPE</dt>
          <dd>{{ pct(data.metrics.smape) }}</dd>
        </div>
      </dl>
      <p v-else class="muted">暂无可配对的实绩，暂不计算误差指标。</p>
      <div class="table-wrap">
        <table aria-label="预测期逐月实绩复核">
          <thead>
            <tr>
              <th>月份</th>
              <th class="num">归档预测（辆）</th>
              <th class="num">实际销量（辆）</th>
              <th class="num">误差（辆）</th>
              <th>配对状态</th>
            </tr>
          </thead>
          <tbody id="outcomeRows">
            <tr v-for="point in data.points" :key="point.month">
              <td>{{ point.month }}</td>
              <td class="num">{{ fmt(point.predicted) }}</td>
              <td class="num">{{ fmt(point.actual) }}</td>
              <td class="num">
                {{ point.error != null && point.error > 0 ? '+' : '' }}{{ fmt(point.error) }}
              </td>
              <td class="wrap">{{ point.status }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <small>误差为归档整数预测减实际销量，正值表示高估。仅已配对月份计入指标，缺失实绩不按零计。</small>
      <details>
        <summary>市场版本摘要（SHA-256）</summary>
        <p>
          预测归档时 · <code>{{ data.forecast_digest }}</code>
        </p>
        <p>
          实绩复核时 · <code>{{ data.version_digest }}</code>
        </p>
      </details>
    </template>
  </section>
</template>

<style scoped>
.outcomes {
  border-top: 1px solid var(--line);
  padding-top: 16px;
  overflow-wrap: anywhere;
}
</style>
