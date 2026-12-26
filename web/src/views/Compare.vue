<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { FileDown, GitCompareArrows, Save, ArrowUpRight } from '@lucide/vue'
import { api, download, post, query } from '../api'
import { horizons, useForecastVehicle } from '../composables/useForecastVehicle'
import ForecastEvidence from '../components/ForecastEvidence.vue'
import { dateTime, fmt, pct, useAction, useLoad } from '../api/view'
import { versionTitle } from '../api/terms'
import { useSession } from '../stores/session'
import RollingStudy from '../components/RollingStudy.vue'
import PeerStudy from '../components/PeerStudy.vue'
import RecommendationStudy from '../components/RecommendationStudy.vue'
import Recommendation from '../components/Recommendation.vue'
import Feedback from '../components/Feedback.vue'
import LineChart from '../components/LineChart.vue'
import SortTh from '../components/SortTh.vue'

defineOptions({ name: 'CompareView' })

interface Result {
  algorithm: string
  status: string
  reason?: string | null
  mae: number | null
  rmse: number | null
  mape: number | null
  smape: number | null
  validation_forecast: number[]
  forecast: number[]
}
interface Comparison {
  vehicle: string
  energy_type: string
  maker?: string
  observations: Record<string, string | number | null>[]
  history_labels: string[]
  history_values: number[]
  forecast_labels: string[]
  version_key: string
  spec_revision: string
  source_digest: string
  version_digest: string
  last_observation: string
  as_of: string
  stale: boolean
  date_note: string
  results?: Result[]
  executed_at?: string
  test_months: number
  train_months: number
  protocol?: string
  best_by_rmse?: string
  snapshot_token?: string
}
type Metric = 'rmse' | 'mae' | 'mape' | 'smape'

const session = useSession()
const {
  vehicle,
  horizon,
  candidates,
  suggestions,
  hint,
  search,
  searching,
  searchError,
  historyData,
  historyLoading,
  historyError,
  loadHistory,
} = useForecastVehicle()
const saved = ref<number>()
const validating = ref(false)
const model = ref('')
const criterion = ref<Metric>('rmse')
const tableSort = ref('rmse')
const tableOrder = ref<'asc' | 'desc'>('asc')
const { data, loading, error, load, reset } = useLoad<Comparison>()
const { busy, problem, perform } = useAction()
const blocked = computed(
  () => loading.value || busy.value || !historyData.value || historyData.value.history_months < 22,
)
const params = computed(() => ({
  vehicle: vehicle.value.trim(),
  horizon: horizon.value,
  energy_type: session.energy,
}))
const metrics: { key: Metric; label: string; note: string }[] = [
  { key: 'rmse', label: 'RMSE', note: '均方根误差，对大误差更敏感' },
  { key: 'mae', label: 'MAE', note: '平均绝对误差' },
  { key: 'mape', label: 'MAPE', note: '平均绝对百分比误差，排除实际销量为零的月份' },
  { key: 'smape', label: 'sMAPE', note: '对称平均绝对百分比误差' },
]
function isPercent(key: Metric) {
  return key === 'mape' || key === 'smape'
}
const activeMetric = computed(() => metrics.find((metric) => metric.key === criterion.value)!)
const results = computed(() => data.value?.results ?? [])
const succeeded = (value: Metric) =>
  results.value
    .filter((r) => r.status === '成功' && r[value] != null)
    .sort((a, b) => a[value]! - b[value]!)
const ranking = computed(() => {
  const rows = succeeded(criterion.value)
  const largest = rows.at(-1)?.[criterion.value] ?? 0
  return rows.map((r) => ({
    name: r.algorithm,
    score: r[criterion.value]!,
    fraction: largest ? r[criterion.value]! / largest : 0,
  }))
})
const rows = computed(() => {
  const key = tableSort.value as Metric | 'status'
  const list = [...results.value]
  const sign = tableOrder.value === 'desc' ? -1 : 1
  if (key === 'status') return list.sort((a, b) => a.status.localeCompare(b.status, 'zh') * sign)
  // 缺失指标始终排在表格末尾，保留未收敛模型可供核对的误差值。
  return list.sort((a, b) => {
    const x = a[key]
    const y = b[key]
    if (x == null && y == null) return a.algorithm.localeCompare(b.algorithm, 'zh')
    if (x == null) return 1
    if (y == null) return -1
    return (x - y) * sign
  })
})
function sortBy(field: string, numeric: boolean) {
  if (tableSort.value === field) tableOrder.value = tableOrder.value === 'asc' ? 'desc' : 'asc'
  else {
    tableSort.value = field
    tableOrder.value = numeric ? 'asc' : 'desc'
  }
}
const chosen = computed(() =>
  model.value ? results.value.filter((r) => r.algorithm === model.value) : succeeded('rmse').slice(0, 3),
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
  const all = results.value.map(row)
  const series = chosen.value
    .map(row)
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
    rows: all,
    months,
    start,
  }
})
const bestLink = computed(() => ({
  path: '/forecast',
  query: {
    vehicle: data.value?.vehicle || vehicle.value.trim(),
    algorithm: data.value?.best_by_rmse || '',
    digest: data.value?.version_digest,
    energy: session.energy,
    horizon: horizon.value,
  },
}))

watch([vehicle, horizon], () => {
  reset()
  saved.value = undefined
  problem.value = ''
  model.value = ''
})
async function run() {
  if (blocked.value) return
  saved.value = undefined
  problem.value = ''
  model.value = ''
  const digest = historyData.value?.version_digest
  await load(async (signal) => {
    const result = await api<Comparison>('/api/compare' + query(params.value), { signal })
    if (result.version_digest !== digest)
      throw new Error('所选车型的市场版本已经变化，请刷新历史销量后重新比较。')
    return result
  })
  validating.value = !!data.value?.stale
}
function save() {
  const comparison = data.value
  if (!comparison?.snapshot_token || saved.value) return
  return perform(async (signal) => {
    const result = await post<{ id: number; saved: boolean }>('/api/forecast-runs', { comparison })
    if (signal.aborted || comparison !== data.value) return
    if (!result.saved || !result.id) throw new Error('服务器未确认保存，请到报告中心核对。')
    saved.value = result.id
    session.notify('实验已保存到报告中心', 'success')
  })
}
function exportFile(ext: 'xlsx' | 'md') {
  const base = saved.value ? '/api/forecast-runs/' + saved.value : '/api/experiment'
  const path = ext === 'xlsx' ? '/export.xlsx' : '/report.md'
  return perform((signal) =>
    download(
      base +
        path +
        (saved.value ? '' : query({ ...params.value, version_digest: data.value?.version_digest })),
      vehicle.value + '_模型对比' + (saved.value ? '_' + saved.value : '') + '.' + ext,
      signal,
    ),
  )
}
</script>

<template>
  <div class="stack compare">
    <section class="panel stack">
      <form class="toolbar" @submit.prevent="run">
        <label
          >车型名称
          <input
            v-model="vehicle"
            type="search"
            required
            :disabled="busy"
            list="compareVehicleList"
            id="compareVehicleInput"
            placeholder="输入或选择车型"
            maxlength="100"
          />
          <datalist id="compareVehicleList">
            <option v-for="(v, i) in candidates" :key="i" :value="v.vehicle">{{ v.maker }}</option>
          </datalist>
        </label>
        <label
          >预测周期
          <select
            id="compareHorizonSelect"
            v-model.number="horizon"
            :disabled="busy || historyData?.stale"
          >
            <option v-for="n in horizons" :key="n" :value="n">外推 {{ n }} 个月</option>
          </select>
        </label>
        <button class="primary" id="compareBtn" :disabled="blocked">
          <GitCompareArrows :size="16" />{{ loading ? '正在比较…' : '运行比较' }}
        </button>
      </form>
      <Feedback :error="searchError" :on-retry="search" />
      <small v-if="searching" role="status">正在查找车型…</small>
      <p v-else-if="hint" role="status" class="notice">{{ hint }}</p>
      <Feedback :error="historyError" :on-retry="loadHistory" />
      <small v-if="historyLoading" role="status">正在核对连续样本…</small>
      <p v-else-if="historyData && historyData.history_months < 22" class="notice" role="status">
        {{ historyData.vehicle }} 仅有
        {{ historyData.history_months }} 个月连续销量，暂不能进行统一模型比较。
        <RouterLink
          v-if="historyData.history_months >= 8 && !historyData.stale"
          :to="{ path: '/forecast', query: { vehicle: historyData.vehicle, horizon } }"
          >进入单车预测 <ArrowUpRight :size="14"
        /></RouterLink>
      </p>
      <small v-else-if="historyData && !data"
        >{{ historyData.history_labels[0] }} 至 {{ historyData.last_observation }} · 连续
        {{ historyData.history_months }} 个月 ·
        {{ historyData.stale ? '仅历史回测' : '可回测与外推' }}</small
      >
      <p class="note">
        单次留出比较至少需要 22
        个月连续销量。各算法使用相同的训练集和测试集，按时间顺序留出最近月份验证。预测周期只影响外推时长，缺少截止月销量的车型仅做历史回测。
      </p>
    </section>
    <RollingStudy />
    <PeerStudy />
    <RecommendationStudy />
    <Recommendation
      v-if="historyData"
      :vehicle="historyData.vehicle"
      :horizon="horizon"
      :digest="historyData.version_digest"
      :disabled="busy || loading"
      compare
    />
    <Feedback :error="error" :loading="loading" :on-retry="run" label="正在逐一拟合算法并计算误差…" />
    <section v-if="!data && !loading && suggestions.length" class="panel stack">
      <header class="section-head">
        <h2>选择对比车型<small>按累计销量排序</small></h2>
        <small>点击车系填入上方设置</small>
      </header>
      <div class="samples">
        <button
          v-for="(v, i) in suggestions"
          :key="i"
          type="button"
          :disabled="v.ambiguous"
          :aria-pressed="v.vehicle === vehicle && !v.ambiguous"
          @click="vehicle = v.vehicle"
        >
          <span
            ><b>{{ v.vehicle }}</b
            ><small>{{ v.maker }} · {{ v.energy_type }}</small></span
          >
          <span v-if="v.ambiguous"
            ><small>同名车系 · 编号 {{ v.vehicle_id || '缺失' }}，请核验身份</small></span
          >
          <span v-else
            ><b>{{ fmt(v.total_sales) }} 辆</b
            ><small>末月 {{ v.latest_month }} · {{ fmt(v.latest_sales) }} 辆</small></span
          >
        </button>
      </div>
    </section>
    <template v-if="data && display">
      <div class="kpis">
        <div class="kpi hero">
          <small>{{ data.energy_type }}</small><b>{{ data.vehicle }}</b
          ><span>{{ data.maker || data.observations.at(-1)?.厂商 }}</span>
        </div>
        <div class="kpi">
          <small>测试期 RMSE 最低的算法</small
          ><b class="metric">{{ data.best_by_rmse || '没有合格模型' }}</b
          ><span v-if="data.best_by_rmse"
            >训练 {{ data.train_months }} 个月 · 测试 {{ data.test_months }} 个月</span
          >
        </div>
        <div class="kpi">
          <small>预测周期</small>
          <b>{{ data.stale ? '仅回测' : horizon + ' 个月' }}</b>
          <span v-if="data.stale">末次观测 {{ data.last_observation }}</span>
          <span v-else>{{ data.forecast_labels[0] }} 至 {{ data.forecast_labels.at(-1) }}</span>
        </div>
        <div class="kpi">
          <small>执行时间</small><b class="metric">{{ dateTime(data.executed_at) }}</b
          ><span>数据版本：{{ versionTitle(data.version_key) }}</span>
        </div>
      </div>

      <section class="panel stack">
        <header class="section-head">
          <h2>
            误差排名<small
              >测试集 {{ data.history_labels[data.train_months] }} 至 {{ data.last_observation }}</small
            >
          </h2>
          <div class="segmented" role="group" aria-label="误差排名指标">
            <button
              v-for="metric in metrics"
              :key="metric.key"
              type="button"
              :aria-pressed="criterion === metric.key"
              :title="metric.note"
              @click="criterion = metric.key"
            >
              {{ metric.label }}
            </button>
          </div>
        </header>
        <p class="note">
          {{ activeMetric.note }}（{{
            isPercent(criterion) ? '%' : '辆'
          }}）。按误差升序排列，仅统计成功模型。切换指标不改变按 RMSE
          选出的模型。此区间参与了选模，独立检验见滚动回测。
        </p>
        <ol id="scoreRanking" class="ranking">
          <li v-for="item in ranking" :key="item.name">
            <span>{{ item.name }}</span>
            <div><i :style="{ width: 100 * item.fraction + '%' }"></i></div>
            <b>{{ fmt(item.score) }}</b>
          </li>
        </ol>
        <Feedback
          v-if="!ranking.length"
          :empty="true"
          empty-text="没有可用于本项排名的结果，请查看下表中的指标和运行状态。"
        />
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <SortTh
                  field="status"
                  :numeric="false"
                  label="算法 / 运行状态"
                  :sort="tableSort"
                  :order="tableOrder"
                  @select="sortBy"
                />
                <SortTh
                  v-for="metric in metrics"
                  :key="metric.key"
                  :field="metric.key"
                  :numeric="true"
                  :label="metric.label + (isPercent(metric.key) ? '（%）' : '（辆）')"
                  :sort="tableSort"
                  :order="tableOrder"
                  @select="sortBy"
                />
                <th>说明</th>
              </tr>
            </thead>
            <tbody id="compareTable">
              <tr v-for="r in rows" :key="r.algorithm">
                <td>
                  <div class="algo">
                    <b>{{ r.algorithm }}</b>
                    <span v-if="r.algorithm === data.best_by_rmse" class="tag good">RMSE 最低</span>
                    <span :class="['tag', r.status === '成功' ? 'good' : 'warn']">{{ r.status }}</span>
                  </div>
                </td>
                <td v-for="metric in metrics" :key="metric.key" class="num">
                  {{ isPercent(metric.key) ? pct(r[metric.key]) : fmt(r[metric.key]) }}
                </td>
                <td class="wrap">
                  {{ r.reason || (r.status.includes('未收敛') ? '仅供核对，未参与评选' : '—') }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="toolbar">
          <RouterLink v-if="data.best_by_rmse && !data.stale" class="button primary" :to="bestLink"
            >用 {{ data.best_by_rmse }} 生成单车预测 <ArrowUpRight :size="15"
          /></RouterLink>
          <RouterLink to="/research">前往专题研究比较多车型</RouterLink>
        </div>
        <p class="note">{{ data.protocol }}</p>
      </section>

      <section class="panel">
        <header class="section-head">
          <h2>
            {{ validating ? '测试期回测曲线' : '历史销量与各算法外推' }}
            <small>{{
              validating
                ? '实线为实际销量，虚线为各算法在测试期的预测'
                : '实线为实际销量，虚线为各算法的外推预测'
            }}</small>
          </h2>
          <div class="toolbar">
            <select id="compareModelSelect" v-model="model" aria-label="图表模型">
              <option value="">按测试 RMSE 取前三</option>
              <option
                v-for="r in results"
                :key="r.algorithm"
                :value="r.algorithm"
                :disabled="!r.validation_forecast.length"
              >
                {{ r.algorithm }}
              </option>
            </select>
            <button type="button" :disabled="data.stale" @click="validating = !validating">
              {{ validating ? '查看外推' : '查看回测' }}
            </button>
          </div>
        </header>
        <Feedback
          v-if="display.series.length === 1"
          empty
          empty-text="所选范围没有可用的预测曲线，请核对模型运行状态。"
        />
        <LineChart v-else id="compareChart" :labels="display.labels" :series="display.series" />
        <p class="notice">{{ data.date_note }}</p>
      </section>

      <section class="panel stack">
        <header class="section-head">
          <h2>{{ validating ? '逐月回测' : '逐月外推' }}<small>各算法逐月数值 · 辆</small></h2>
        </header>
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
        <p class="note">
          表格列出全部算法，缺失值以“—”表示。上方折线图默认展示测试期 RMSE 最低的三个成功模型。
        </p>
      </section>

      <section class="panel stack">
        <header class="section-head">
          <h2>保存与导出<small>实验归档后可在报告中心查看、下载和重跑</small></h2>
        </header>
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
          <RouterLink :to="saved ? { path: '/reports', query: { id: saved } } : '/reports'" class="push"
            >查看报告中心 <ArrowUpRight :size="14"
          /></RouterLink>
        </div>
        <small>{{
          saved ? '导出使用已保存的实验快照。' : '直接导出将重新计算。先保存实验可按本次结果导出。'
        }}</small>
        <p v-if="problem" class="error" role="alert">{{ problem }}</p>
      </section>

      <ForecastEvidence :data="data" />
    </template>
  </div>
</template>

<style scoped>
.samples {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(320px, 100%), 1fr));
  gap: 10px;
}
.samples button {
  justify-content: space-between;
  padding: 14px;
  text-align: left;
  white-space: normal;
  overflow-wrap: anywhere;
}
.samples button[aria-pressed='true'] {
  background: #eff9f6;
  border-color: var(--teal);
  color: var(--teal);
}
.samples button span {
  display: grid;
  gap: 4px;
}
.samples button span:last-child {
  text-align: right;
}
.compare .button {
  white-space: normal;
  overflow-wrap: anywhere;
}
@media (max-width: 520px) {
  .compare form label:first-child,
  .compare form input {
    width: 100%;
  }
  .compare form label:nth-child(2),
  .compare form .primary {
    flex: 1;
  }
}
.ranking {
  list-style: none;
  margin: 0;
  padding: 4px 0;
}
.ranking li {
  display: grid;
  grid-template-columns: 110px minmax(12px, 1fr) 110px;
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
.algo {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
@media (max-width: 750px) {
  .ranking li {
    grid-template-columns: 82px minmax(10px, 1fr) 74px;
    font-size: 12px;
    gap: 5px;
  }
}
</style>
