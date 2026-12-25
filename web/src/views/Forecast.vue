<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ArrowRight, CarFront, ChartNoAxesCombined, FileDown, Info } from '@lucide/vue'
import { download, query } from '../api'
import { horizons, useForecastVehicle, type VehicleHistory } from '../composables/useForecastVehicle'
import ForecastEvidence from '../components/ForecastEvidence.vue'
import { fmt, pct, useAction, useLoad } from '../api/view'
import { versionTitle } from '../api/terms'
import { useSession } from '../stores/session'
import Feedback from '../components/Feedback.vue'
import LineChart from '../components/LineChart.vue'

defineOptions({ name: 'ForecastView' })

interface Metrics {
  mae: number
  rmse: number
  mape: number | null
  smape?: number | null
  test_months: number
  train_months?: number
  validation_model: string
}
interface Prediction extends Omit<VehicleHistory, 'history_months'> {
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
interface CatalogItem {
  name: string
  kind: string
  family?: string
  min_train_months?: number
  available: boolean
  reason?: string
}

const session = useSession()
const route = useRoute()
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
const routeAlgorithm = () =>
  typeof route.query.algorithm === 'string' ? route.query.algorithm.trim() || 'auto' : 'auto'
const algorithm = ref(routeAlgorithm())
const resultPanel = ref<HTMLElement>()
const reached = ref(1)
const { data, loading, error, load, reset } = useLoad<Prediction>()
const catalog = useLoad<{ items: CatalogItem[] }>()
function loadCatalog() {
  return catalog.load('/api/algorithms')
}
const { busy, problem, perform } = useAction()

const steps = ['选择车型', '查看历史销量', '选择预测周期', '选择预测算法', '执行预测', '查看预测结果']
const params = computed(() =>
  query({
    vehicle: vehicle.value.trim(),
    horizon: horizon.value,
    energy_type: session.energy,
    algorithm: algorithm.value,
  }),
)
const algorithms = computed(() =>
  (catalog.data.value?.items ?? []).filter((item) => item.kind === 'compare'),
)
const chosen = computed(() => algorithms.value.find((item) => item.name === algorithm.value))
const compareLink = computed(() => ({
  path: '/compare',
  query: { vehicle: vehicle.value.trim(), horizon: horizon.value },
}))
// 实际销量为实线，预测销量为虚线并使用不同颜色；连接点只画在实际观测上。
const display = computed(() => {
  const d = data.value
  if (!d) return null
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
})
const stage = computed(() => {
  if (loading.value) return 5
  if (data.value) return 6
  if (historyData.value) return Math.max(2, Math.min(reached.value, 4))
  return 1
})
const unavailable = computed(() => {
  const h = historyData.value
  if (!h) return ''
  if (h.stale)
    return h.history_months >= 22
      ? '该车型在数据截止月没有销量记录，可前往模型评估与比较查看历史回测。'
      : '该车型在数据截止月没有销量记录，连续样本也不足 22 个月，暂不能进行模型比较。'
  if (h.history_months < 8) return '单车预测至少需要 8 个月连续销量，请选择其他车型。'
  if (algorithm.value !== 'auto' && !chosen.value && catalog.data.value)
    return '算法目录中没有此模型，请重新选择。'
  if (chosen.value && !chosen.value.available) return chosen.value.reason || '所选算法在当前环境不可用'
  if (chosen.value && h.history_months < (chosen.value.min_train_months ?? 0))
    return (
      chosen.value.name +
      ' 至少需要 ' +
      chosen.value.min_train_months +
      ' 个月连续销量，当前只有 ' +
      h.history_months +
      ' 个月'
    )
  return ''
})
const blocked = computed(
  () =>
    loading.value ||
    busy.value ||
    !historyData.value ||
    !!unavailable.value ||
    (algorithm.value !== 'auto' && !chosen.value),
)
watch(
  () => route.query,
  () => {
    if (route.path === '/forecast') algorithm.value = routeAlgorithm()
  },
)
watch([vehicle, horizon, algorithm], () => {
  reset()
  problem.value = ''
})
watch(vehicle, () => (reached.value = 1))
watch(horizon, () => (reached.value = Math.max(reached.value, 3)))
watch(algorithm, () => (reached.value = 4))
void loadCatalog()

async function run() {
  if (blocked.value) return
  problem.value = ''
  await load('/api/forecast' + params.value)
  if (data.value) {
    await nextTick()
    resultPanel.value?.focus({ preventScroll: true })
    resultPanel.value?.scrollIntoView({ block: 'start' })
  }
}
function exportFile(ext: 'xlsx' | 'md') {
  const path = ext === 'xlsx' ? '/export.xlsx' : '/report.md'
  return perform((signal) =>
    download(
      '/api/experiment' +
        path +
        query({ vehicle: vehicle.value.trim(), horizon: horizon.value, energy_type: session.energy }),
      vehicle.value.trim() + '_模型对比.' + ext,
      signal,
    ),
  )
}
</script>

<template>
  <div class="stack forecast">
    <ol class="stepper panel" aria-label="预测流程">
      <li
        v-for="(title, i) in steps"
        :key="title"
        :class="{ current: stage === i + 1, done: stage > i + 1 }"
        :aria-current="stage === i + 1 ? 'step' : undefined"
      >
        <span>{{ title }}</span>
      </li>
    </ol>

    <div class="workspace-grid">
      <section class="panel stack vehicle-picker" aria-label="选择车型">
        <label
          >车型名称
          <input
            v-model="vehicle"
            required
            type="search"
            :disabled="busy"
            list="vehicleList"
            id="vehicleInput"
            placeholder="输入或选择车型"
            maxlength="100"
          />
          <datalist id="vehicleList">
            <option v-for="(v, i) in candidates" :key="i" :value="v.vehicle">{{ v.maker }}</option>
          </datalist>
        </label>
        <Feedback :error="searchError" :on-retry="search" />
        <small v-if="searching" role="status">正在查找车型…</small>
        <small v-else-if="hint" role="status">{{ hint }}</small>
        <div v-if="suggestions.length" class="quick">
          <small>按累计销量排序</small>
          <button
            v-for="(v, i) in suggestions"
            :key="i"
            type="button"
            :disabled="v.ambiguous || busy"
            :aria-pressed="vehicle === v.vehicle && !v.ambiguous"
            :title="
              v.ambiguous
                ? '同名车系，需核验身份'
                : v.maker + ' · ' + v.energy_type + ' · ' + fmt(v.total_sales) + ' 辆'
            "
            @click="vehicle = v.vehicle"
          >
            <CarFront :size="15" /><span>{{ v.vehicle }}</span>
          </button>
        </div>
      </section>
      <div class="panel history">
        <Feedback
          :error="historyError"
          :loading="historyLoading"
          :on-retry="loadHistory"
          label="正在读取历史销量…"
        />
        <section v-if="historyData" class="stack" id="historyPanel" aria-labelledby="historyHeading">
          <header class="section-head">
            <h2 id="historyHeading">
              历史销量<small>{{ historyData.vehicle }} · {{ historyData.mode }}</small>
            </h2>
            <small>{{ historyData.version }}</small>
          </header>
          <dl class="facts">
            <div>
              <dt>厂商</dt>
              <dd>{{ historyData.maker }}</dd>
            </div>
            <div>
              <dt>能源类型</dt>
              <dd>{{ historyData.energy_type }}</dd>
            </div>
            <div>
              <dt>连续样本</dt>
              <dd>{{ historyData.history_months }} 个月</dd>
            </div>
            <div>
              <dt>观测区间</dt>
              <dd>{{ historyData.history_labels[0] }} — {{ historyData.last_observation }}</dd>
            </div>
          </dl>
          <LineChart
            id="historyChart"
            :labels="historyData.history_labels"
            :series="[{ name: '实际销量', values: historyData.history_values }]"
          />
          <p class="notice">{{ historyData.date_note }}</p>
        </section>
        <section v-else-if="!historyLoading && !historyError" class="placeholder">
          <Info :size="16" />输入车型后，这里会显示它的历史销量、样本长度和数据版本。
        </section>
      </div>
      <form class="panel stack setup" @submit.prevent="run">
        <header class="section-head">
          <h2>预测设置</h2>
          <RouterLink v-if="historyData && historyData.history_months >= 22" :to="compareLink">
            模型评估与比较 <ArrowRight :size="14" />
          </RouterLink>
        </header>
        <label
          >预测周期
          <select id="horizonSelect" v-model.number="horizon" :disabled="busy">
            <option v-for="n in horizons" :key="n" :value="n">外推 {{ n }} 个月</option>
          </select>
        </label>
        <label
          >预测算法
          <select id="algorithmSelect" v-model="algorithm" :disabled="busy">
            <option value="auto">自动选择</option>
            <option
              v-for="item in algorithms"
              :key="item.name"
              :value="item.name"
              :disabled="!item.available"
            >
              {{ item.name }} ·
              {{
                item.available
                  ? '至少 ' + Math.max(8, item.min_train_months || 0) + ' 个月'
                  : '当前不可用'
              }}
            </option>
          </select>
        </label>
        <Feedback :error="catalog.error.value" :on-retry="loadCatalog" />
        <p v-if="catalog.loading.value" role="status" class="note">正在读取算法目录…</p>
        <p v-else-if="algorithm === 'auto'" class="note">
          至少需要 8 个月连续销量。按样本长度与拟合情况选用 SARIMA、Holt-Winters、季节性朴素或均值基线。
        </p>
        <p v-else-if="chosen" class="note">{{ chosen.family }}模型，使用模型比较中的同一组参数。</p>
        <button class="primary" id="forecastBtn" :disabled="blocked" type="submit">
          <ChartNoAxesCombined :size="16" />{{ loading ? '正在预测…' : '执行预测' }}
        </button>
        <p v-if="unavailable" class="notice">{{ unavailable }}</p>
      </form>
    </div>
    <Feedback :error="error" :loading="loading" :on-retry="run" label="正在拟合模型、计算验证误差…" />
    <section
      v-if="data && display"
      ref="resultPanel"
      class="stack results"
      aria-label="预测结果"
      tabindex="-1"
    >
      <div class="kpis">
        <div class="kpi hero">
          <small>车型 · {{ historyData?.energy_type || data.energy_type }}</small
          ><b>{{ data.vehicle }}</b
          ><span>{{ data.maker || versionTitle(data.version_key) }}</span>
        </div>
        <div class="kpi">
          <small>预测模型</small><b class="metric">{{ data.model }}</b
          ><span>{{ data.algorithm ? '指定算法' : '自动选择' }}</span>
        </div>
        <div class="kpi">
          <small>最终模型训练期</small><b>{{ data.history_values.length }} 个月</b
          ><span>{{ data.history_labels[0] }} 至 {{ data.last_observation }}</span>
        </div>
        <div class="kpi">
          <small>外推区间</small><b>{{ data.forecast_labels.length }} 个月</b
          ><span>{{ data.forecast_labels[0] }} 至 {{ data.forecast_labels.at(-1) }}</span>
        </div>
      </div>
      <section class="panel">
        <header class="section-head">
          <h2>历史销量与预测<small>实线为实际销量，虚线为预测销量</small></h2>
          <small>数据版本：{{ versionTitle(data.version_key) }}</small>
        </header>
        <LineChart id="forecastChart" :labels="display.labels" :series="display.series" />
        <p class="notice">{{ data.note }}</p>
      </section>
      <section class="panel stack">
        <header class="section-head">
          <h2>预测结果<small>逐月预测销量 · 辆</small></h2>
        </header>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>月份</th>
                <th>预测销量（辆）</th>
                <th>性质</th>
              </tr>
            </thead>
            <tbody id="forecastPoints">
              <tr v-for="(month, i) in data.forecast_labels" :key="month">
                <td>{{ month }}</td>
                <td>{{ fmt(data.forecast_values[i]) }}</td>
                <td><span class="tag warn">统计估计</span></td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
      <section v-if="data.metrics" class="panel stack">
        <header class="section-head">
          <h2>
            模型验证指标<small>按时间顺序留出最近 {{ data.metrics.test_months }} 个月作为测试集</small>
          </h2>
        </header>
        <dl class="facts">
          <div>
            <dt>MAE · 平均绝对误差（辆）</dt>
            <dd>{{ fmt(data.metrics.mae) }}</dd>
          </div>
          <div>
            <dt>RMSE · 均方根误差（辆）</dt>
            <dd>{{ fmt(data.metrics.rmse) }}</dd>
          </div>
          <div>
            <dt>MAPE · 平均绝对百分比误差</dt>
            <dd>{{ pct(data.metrics.mape) }}</dd>
          </div>
          <div>
            <dt>sMAPE · 对称平均绝对百分比误差</dt>
            <dd>{{ pct(data.metrics.smape) }}</dd>
          </div>
        </dl>
        <p class="note">
          验证使用 {{ data.metrics.validation_model }}，训练
          {{ data.metrics.train_months }} 个月。误差越低越好。
          <template v-if="data.metrics.validation_model !== data.model">
            验证模型和最终外推模型不同，以上指标仅反映验证模型的历史表现。
          </template>
        </p>
      </section>
      <p v-else class="notice">本次未取得留出验证结果，暂无可用的误差指标。</p>
      <ForecastEvidence :data="data" />
      <section v-if="!data.algorithm && data.history_values.length >= 22" class="panel stack">
        <header class="section-head">
          <h2>多模型比较报告</h2>
          <div class="toolbar">
            <button id="exportXlsxBtn" :disabled="busy" @click="exportFile('xlsx')">
              <FileDown :size="15" />导出 Excel
            </button>
            <button id="exportMdBtn" :disabled="busy" @click="exportFile('md')">导出 Markdown</button>
          </div>
        </header>
        <p class="note">
          导出时按当前车型、能源类型和周期重新运行多种算法。报告内容为模型比较结果，可能与上方单车预测不同。
        </p>
        <p v-if="problem" class="error" role="alert">{{ problem }}</p>
      </section>
    </section>
  </div>
</template>

<style scoped>
.stepper {
  padding: 10px 12px;
}
.stepper li {
  margin: 0;
}
.workspace-grid {
  display: grid;
  grid-template-columns: clamp(270px, 25vw, 350px) minmax(0, 1fr);
  gap: 16px;
}
.history {
  grid-area: 1 / 2 / 3 / 3;
  display: grid;
  align-items: center;
}
.history .facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
}
.history .facts > div {
  padding: 10px 14px;
}
.setup,
.vehicle-picker {
  gap: 12px;
}
.setup label select,
.vehicle-picker label input {
  width: 100%;
}
.quick {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.quick small {
  width: 100%;
}
.quick button {
  padding: 4px 7px;
  min-height: 31px;
  font-size: 12px;
  white-space: normal;
  overflow-wrap: anywhere;
}
.quick button[aria-pressed='true'] {
  background: #eff9f6;
  border-color: var(--teal);
  color: var(--teal);
}
.results {
  scroll-margin-top: 80px;
}
.results:focus {
  outline: none;
}
@media (max-width: 740px) {
  .workspace-grid {
    grid-template-columns: minmax(0, 1fr);
    gap: 13px;
  }
  .history {
    grid-area: auto;
  }
}
@media (max-width: 500px) {
  .history .facts > div {
    padding: 10px;
  }
  .history .facts dd {
    font-size: 12px;
  }
}
</style>
