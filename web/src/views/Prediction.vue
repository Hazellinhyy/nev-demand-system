<script setup lang="ts">
import { computed, ref, onScopeDispose, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ChartNoAxesCombined, FileDown, Save, ArrowUpRight, CarFront } from '@lucide/vue'
import { download, post, query } from '../api'
import { useVehicleSearch } from '../api/market'
import { dateTime, fmt, pct, useAction, useLoad } from '../api/view'
import { versionTitle } from '../api/terms'
import { useSession } from '../stores/session'
import Feedback from '../components/Feedback.vue'
import LineChart from '../components/LineChart.vue'

defineOptions({ name: 'PredictionView' })

interface Result {
  algorithm: string
  status: string
  mae: number | null
  rmse: number | null
  mape: number | null
  smape: number | null
  validation_forecast: number[]
  forecast: number[]
}
interface Prediction {
  vehicle: string
  energy_type: string
  maker?: string
  history_labels: string[]
  history_values: number[]
  forecast_labels: string[]
  forecast_values: number[]
  observations: Record<string, string | number | null>[]
  version_key: string
  spec_revision: string
  source_digest: string
  version_digest: string
  last_observation: string
  as_of: string
  stale: boolean
  date_note: string
  note?: string
  model?: string
  metrics?: {
    validation_model: string
    test_months: number
    mae: number
    rmse: number
    mape: number | null
  }
  results?: Result[]
  executed_at?: string
  test_months: number
  train_months: number
  protocol?: string
  best_by_rmse?: string
  snapshot_token?: string
}
const session = useSession()
const route = useRoute()
const compare = route.path === '/compare'
const vehicle = ref(String(route.query.vehicle || 'Model Y'))
const horizon = ref(6)
const saved = ref<number>()
const validating = ref(false)
const model = ref('')
const { data, loading, error, load, reset } = useLoad<Prediction>()
const {
  data: options,
  error: optionsError,
  search: suggest,
  reset: resetOptions,
} = useVehicleSearch(session.energy)
const { busy, problem, perform } = useAction()
const params = computed(() =>
  query({ vehicle: vehicle.value.trim(), horizon: horizon.value, energy_type: session.energy }),
)
const candidates = computed(() =>
  (data.value?.results || [])
    .filter((r) => r.status === '成功' && r.rmse != null)
    .sort((a, b) => a.rmse! - b.rmse!),
)
const criterion = ref<'rmse' | 'mae'>('rmse')
const ranking = computed(() => {
  const scores = (data.value?.results ?? [])
    .flatMap((r) => {
      const score = r[criterion.value]
      return r.status === '成功' && score != null ? [{ name: r.algorithm, score }] : []
    })
    .sort((a, b) => a.score - b.score)
  const largest = scores.at(-1)?.score ?? 0
  return scores.map((r) => ({ ...r, fraction: largest ? r.score / largest : 0 }))
})
const suggestions = computed(() => options.value?.items.slice(0, 6) ?? [])
const models = computed(() =>
  model.value
    ? data.value?.results?.filter((r) => r.algorithm === model.value) || []
    : candidates.value.slice(0, 3),
)
const display = computed(() => {
  const d = data.value
  if (!d) return null
  const start = validating.value ? d.train_months : d.history_values.length
  const months = validating.value ? d.history_labels.slice(start) : d.forecast_labels
  const row = (r: Result) => ({
    name: r.algorithm,
    values: validating.value ? r.validation_forecast : r.forecast,
  })
  const rows = compare ? (d.results || []).map(row) : [{ name: '预测', values: d.forecast_values }]
  const series = (compare ? models.value.map(row) : rows)
    .filter((r) => r.values?.length)
    .map((r) => ({
      name: r.name,
      values: [...Array(start - 1).fill(null), d.history_values[start - 1], ...r.values],
      dash: true,
      anchor: start - 1,
    }))
  return {
    labels: [...d.history_labels.slice(0, start), ...months],
    series: [{ name: '实际销量', values: d.history_values }, ...series],
    rows,
    months,
    start,
  }
})

let timer: number
let fallback = false
watch(
  () => route.query.vehicle,
  (next) => {
    vehicle.value = String(next || 'Model Y')
  },
)
watch([vehicle, horizon], () => {
  reset()
  saved.value = undefined
  problem.value = ''
})
watch(
  vehicle,
  () => {
    window.clearTimeout(timer)
    if (fallback) return
    resetOptions()
    timer = window.setTimeout(() => suggest(vehicle.value), 280)
  },
  { flush: 'sync' },
)
onScopeDispose(() => window.clearTimeout(timer))
void suggest()?.then(() => {
  if (
    !route.query.vehicle &&
    vehicle.value === 'Model Y' &&
    !options.value?.items.some((v) => v.vehicle === vehicle.value)
  ) {
    fallback = true
    vehicle.value = options.value?.items[0]?.vehicle || vehicle.value
    fallback = false
  }
})

async function run() {
  if (busy.value || loading.value || !vehicle.value.trim()) return
  saved.value = undefined
  problem.value = ''
  model.value = ''
  await load((compare ? '/api/compare' : '/api/forecast') + params.value)
  validating.value = !!data.value?.stale
}
function save() {
  if (!data.value?.snapshot_token || saved.value) return
  return perform(async (signal) => {
    const result = await post<{ id: number }>('/api/forecast-runs', { comparison: data.value })
    if (signal.aborted) return
    saved.value = result.id
    session.notify('实验已保存到报告中心', 'success')
  })
}
function exportFile(ext: 'xlsx' | 'md') {
  const base = saved.value ? '/api/forecast-runs/' + saved.value : '/api/experiment'
  const path = ext === 'xlsx' ? '/export.xlsx' : '/report.md'
  return perform((signal) =>
    download(
      base + path + (saved.value ? '' : params.value),
      vehicle.value + '_模型对比' + (saved.value ? '_' + saved.value : '') + '.' + ext,
      signal,
    ),
  )
}
</script>

<template>
  <div class="stack">
    <section class="panel stack">
      <form class="toolbar" @submit.prevent="run">
        <label
          >车型名称
          <input
            v-model="vehicle"
            required
            :disabled="busy"
            list="vehicleList"
            :id="compare ? 'compareVehicleInput' : 'vehicleInput'"
            placeholder="输入或选择车型"
          />
          <datalist id="vehicleList">
            <option v-for="(v, i) in options?.items" :key="i" :value="v.vehicle">{{ v.maker }}</option>
          </datalist>
        </label>
        <label
          >外推期数
          <select
            :id="compare ? 'compareHorizonSelect' : 'horizonSelect'"
            v-model="horizon"
            :disabled="busy"
          >
            <option v-for="n in 12" :key="n" :value="n">{{ n }} 个月</option>
          </select>
        </label>
        <button
          class="primary"
          :id="compare ? 'compareBtn' : 'forecastBtn'"
          :disabled="loading || busy || !vehicle.trim()"
        >
          <ChartNoAxesCombined :size="16" />{{ compare ? '运行对比' : '开始预测' }}
        </button>
        <RouterLink class="push" :to="{ path: compare ? '/forecast' : '/compare', query: { vehicle } }"
          >{{ compare ? '销量预测' : '模型比较' }} →</RouterLink
        >
      </form>
      <p v-if="optionsError" class="error">车型候选加载失败 · {{ optionsError }}</p>
      <p class="muted">
        从最后一段连续月销量起算，至少需要
        {{
          compare ? '22 个月。过期序列仅做回测' : '8 个月。过期序列可在模型比较中回测'
        }}。预测值为统计估计。
      </p>
    </section>
    <Feedback :error="error" :loading="loading" :on-retry="run" label="正在拟合模型、计算验证误差…" />
    <section class="panel stack" v-if="!data && !loading && suggestions.length">
      <header class="section-head">
        <h2>车系样本</h2>
        <small>{{ session.energy }} · 按累计销量排列</small>
      </header>
      <div class="vehicles">
        <button
          v-for="(v, i) in suggestions"
          :key="i"
          :disabled="v.ambiguous"
          :aria-pressed="vehicle === v.vehicle && !v.ambiguous"
          @click="vehicle = v.vehicle"
        >
          <div class="choice">
            <CarFront :size="17" /><b>{{ v.vehicle }}</b
            ><ArrowUpRight :size="14" class="push" />
          </div>
          <small>{{ v.maker }} · {{ v.energy_type }}</small>
          <div class="sample">
            <b>{{ fmt(v.total_sales) }}</b> 辆
          </div>
          <small v-if="v.ambiguous">同名车系 · 编号 {{ v.vehicle_id || '缺失' }}，需核对身份</small>
          <small v-else>末次观测 {{ v.latest_month }} · {{ fmt(v.latest_sales) }} 辆</small>
        </button>
      </div>
      <small>选择车系会填入上方表单。请核对末次观测月份，样本是否满足连续月份要求以运行结果为准。</small>
    </section>
    <template v-if="data && display">
      <div class="kpis">
        <div class="kpi hero">
          <small>{{ data.energy_type }}</small><b>{{ data.vehicle }}</b
          ><span>{{ data.maker || versionTitle(data.version_key) }}</span>
        </div>
        <div class="kpi">
          <small>连续样本</small><b>{{ data.history_values.length }} 个月</b
          ><span>{{ data.history_labels[0] }} 至 {{ data.last_observation }}</span>
        </div>
        <div class="kpi">
          <small>{{ compare ? '本次测试期最低 RMSE' : '外推模型' }}</small><b class="metric">{{
            data.best_by_rmse || data.model || '没有合格模型'
          }}</b
          ><span v-if="compare"
            >训练 {{ data.train_months }} 个月 · 测试 {{ data.test_months }} 个月</span
          >
        </div>
        <div class="kpi">
          <small>外推区间</small
          ><b>{{ data.stale ? '仅回测' : data.forecast_labels.length + ' 个月' }}</b
          ><span v-if="!data.stale"
            >{{ data.forecast_labels[0] }} 至 {{ data.forecast_labels.at(-1) }}</span
          ><span v-else>停止外推</span>
        </div>
      </div>
      <section class="panel">
        <header class="section-head">
          <h2>{{ validating ? '测试期回测' : '历史销量与预测' }}</h2>
          <div v-if="compare" class="toolbar">
            <select v-model="model" aria-label="图表模型">
              <option value="">按测试 RMSE 取前三</option>
              <option
                v-for="r in data.results"
                :key="r.algorithm"
                :disabled="!r.validation_forecast.length"
              >
                {{ r.algorithm }}
              </option>
            </select>
            <button :disabled="data.stale" @click="validating = !validating">
              {{ validating ? '查看外推' : '查看回测' }}
            </button>
          </div>
        </header>
        <LineChart
          :id="compare ? 'compareChart' : 'forecastChart'"
          :labels="display.labels"
          :series="display.series"
        />
        <p class="notice">{{ data.date_note }}</p>
      </section>
      <section v-if="compare" class="panel stack">
        <header class="section-head">
          <h2>验证指标</h2>
          <small
            >测试集 {{ data.history_labels[data.train_months] }} 至 {{ data.last_observation }} ·
            {{ dateTime(data.executed_at) }}</small
          >
        </header>
        <div v-if="ranking.length" class="ranking">
          <div class="section-head">
            <h3>验证期误差 · 辆</h3>
            <div class="toolbar" role="group" aria-label="误差排名指标">
              <button
                v-for="metric in ['rmse', 'mae'] as const"
                :key="metric"
                :aria-pressed="criterion === metric"
                @click="criterion = metric"
              >
                {{ metric.toUpperCase() }}
              </button>
            </div>
          </div>
          <ol id="scoreRanking">
            <li v-for="item in ranking" :key="item.name">
              <span>{{ item.name }}</span>
              <div><i :style="{ width: 100 * item.fraction + '%' }"></i></div>
              <b>{{ fmt(item.score) }}</b>
            </li>
          </ol>
          <small
            >按{{
              criterion === 'mae' ? '平均绝对误差' : '均方根误差'
            }}从低到高排列，仅统计成功模型。切换指标不改变原实验按 RMSE 选模的结果。</small
          >
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>算法</th>
                <th>MAE</th>
                <th>RMSE</th>
                <th>MAPE</th>
                <th>sMAPE</th>
                <th>运行状态</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in data.results" :key="r.algorithm">
                <td>
                  {{ r.algorithm }}
                  <span v-if="r.algorithm === data.best_by_rmse" class="tag good">RMSE 最低</span>
                </td>
                <td>{{ fmt(r.mae) }}</td>
                <td>{{ fmt(r.rmse) }}</td>
                <td>{{ pct(r.mape) }}</td>
                <td>{{ pct(r.smape) }}</td>
                <td class="wrap">
                  <span :class="['tag', r.status === '成功' ? 'good' : 'warn']">{{ r.status }}</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p class="muted">{{ data.protocol }}</p>
        <div class="toolbar">
          <button
            id="saveRunBtn"
            class="primary"
            :disabled="busy || !!saved || !data.snapshot_token"
            @click="save"
          >
            <Save :size="16" />{{ saved ? '已保存 #' + saved : '保存实验' }}
          </button>
          <button id="exportXlsxBtn" :disabled="busy" @click="exportFile('xlsx')">
            <FileDown :size="16" />导出 Excel
          </button>
          <button id="exportMdBtn" :disabled="busy" @click="exportFile('md')">导出 Markdown</button>
          <RouterLink to="/reports" class="push">查看报告中心 →</RouterLink>
        </div>
        <small>{{
          saved ? '导出使用已保存的实验快照。' : '直接导出将重新计算。先保存实验可按本次结果导出。'
        }}</small>
        <p v-if="problem" class="error">{{ problem }}</p>
      </section>
      <section v-else-if="data.metrics" class="panel">
        <h2>留出验证 · {{ data.metrics.test_months }} 个月</h2>
        <dl class="facts">
          <div>
            <dt>验证模型</dt>
            <dd>{{ data.metrics.validation_model }}</dd>
          </div>
          <div>
            <dt>MAE</dt>
            <dd>{{ fmt(data.metrics.mae) }}</dd>
          </div>
          <div>
            <dt>RMSE</dt>
            <dd>{{ fmt(data.metrics.rmse) }}</dd>
          </div>
          <div>
            <dt>MAPE</dt>
            <dd>{{ pct(data.metrics.mape) }}</dd>
          </div>
        </dl>
      </section>
      <section class="panel">
        <h2>{{ validating ? '逐月回测' : '逐月预测' }} · 辆</h2>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>月份</th>
                <th v-if="validating">实际销量</th>
                <th v-for="r in display.rows" :key="r.name">{{ r.name }}</th>
              </tr>
            </thead>
            <tbody id="forecastPoints">
              <tr v-for="(month, i) in display.months" :key="month">
                <td>{{ month }}</td>
                <td v-if="validating">{{ fmt(data.history_values[display.start + i]) }}</td>
                <td v-for="r in display.rows" :key="r.name">{{ fmt(r.values[i]) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
      <details class="panel">
        <summary>样本明细与能源依据 · {{ data.observations.length }} 条</summary>
        <p class="muted">{{ versionTitle(data.version_key) }} · 销量作为需求的近似观测指标。</p>
        <details v-if="session.analyst && compare">
          <summary>实验复现信息</summary>
          <p>参数版本 · {{ data.spec_revision || '未记录' }}</p>
          <p>
            销量来源校验值 · <code>{{ data.source_digest }}</code>
          </p>
          <p>
            市场版本校验值 · <code>{{ data.version_digest }}</code>
          </p>
        </details>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>月份</th>
                <th>排名</th>
                <th>厂商</th>
                <th>销量</th>
                <th>能源类别</th>
                <th>依据及生效月</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(r, i) in data.observations" :key="i">
                <td>{{ r.月份 }}</td>
                <td>{{ r.排名 ?? '—' }}</td>
                <td>{{ r.厂商 }}</td>
                <td>{{ r.销量 }}</td>
                <td>{{ r.能源类别 }}</td>
                <td class="wrap">{{ r.依据及生效月 }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </details>
    </template>
  </div>
</template>

<style scoped>
.vehicles {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}
.vehicles button {
  display: block;
  white-space: normal;
  text-align: left;
  padding: 18px;
  border: 1px solid var(--line);
  border-radius: 12px;
  overflow-wrap: anywhere;
}
.vehicles button[aria-pressed='true'] {
  background: #eff9f6;
  border-color: #4f9e95;
}
.choice {
  display: flex;
  gap: 9px;
  align-items: center;
  font-size: 15px;
  margin-bottom: 4px;
}
.choice svg {
  color: var(--teal);
}
.sample {
  margin-top: 18px;
  color: var(--muted);
}
.sample b {
  color: var(--ink);
  font-size: 23px;
  letter-spacing: -0.035em;
}
.ranking {
  background: #f6f9f9;
  padding: 16px;
  border-radius: 10px;
}
.ranking button {
  font-size: 12px;
  min-height: 29px;
  padding: 4px 10px;
}
.ranking button[aria-pressed='true'] {
  color: white;
  background: var(--blue);
  border-color: transparent;
}
.ranking ol {
  list-style: none;
  margin: 16px 0;
  padding: 0;
}
.ranking li {
  display: grid;
  grid-template-columns: 95px minmax(12px, 1fr) 95px;
  align-items: center;
  font-size: 13px;
  gap: 12px;
}
.ranking li b {
  text-align: right;
  font-weight: 600;
}
.ranking li div,
.ranking li i {
  display: block;
  height: 8px;
  border-radius: 3px;
  background: #e2eaed;
}
.ranking li i {
  background: #83a5b1;
}
.ranking li:first-child i {
  background: var(--teal);
}
.ranking li:first-child {
  color: var(--teal);
  font-weight: 650;
}
@media (max-width: 750px) {
  .vehicles {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .ranking {
    padding: 12px;
  }
  .ranking li {
    grid-template-columns: 82px minmax(10px, 1fr) 74px;
    font-size: 12px;
    gap: 5px;
  }
}
@media (max-width: 530px) {
  .vehicles {
    grid-template-columns: 1fr;
  }
  .vehicles button {
    padding: 14px;
  }
  .sample {
    margin-top: 9px;
  }
}
</style>
