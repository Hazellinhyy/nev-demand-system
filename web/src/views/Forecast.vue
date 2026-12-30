<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  ArrowRight,
  FlaskConical,
  CarFront,
  ChartNoAxesCombined,
  FileDown,
  FileText,
  Info,
} from '@lucide/vue'
import { api, download, post, query } from '../api'
import { peerName } from '../api/validation'
import { horizons, useForecastVehicle } from '../composables/useForecastVehicle'
import ContextStudy from '../components/ContextStudy.vue'
import ForecastEvidence from '../components/ForecastEvidence.vue'
import { fmt, pct, useAction, useLoad } from '../api/view'
import { versionTitle } from '../api/terms'
import { useSession } from '../stores/session'
import Recommendation from '../components/Recommendation.vue'
import Feedback from '../components/Feedback.vue'
import LineChart from '../components/LineChart.vue'

defineOptions({ name: 'ForecastView' })

import { predictionSeries, type Prediction } from '../api/prediction'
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
const router = useRouter()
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
const studyOpen = ref(false)
watch([historyData, horizon], () => {
  studyOpen.value = false
})
const routeAlgorithm = () =>
  typeof route.query.algorithm === 'string' ? route.query.algorithm.trim() || 'auto' : 'auto'
const algorithm = ref(routeAlgorithm())
const linkedPeriod = () =>
  route.query.from === 'rolling' && horizons.includes(Number(route.query.horizon))
    ? Number(route.query.horizon)
    : undefined
const recommendationPeriod = ref<number | undefined>(linkedPeriod())
function chooseRecommendation(name: string) {
  recommendationPeriod.value = horizon.value
  algorithm.value = name
}
watch(
  vehicle,
  () => {
    if (recommendationPeriod.value) algorithm.value = 'auto'
    recommendationPeriod.value = undefined
  },
  { flush: 'sync' },
)
const resultPanel = ref<HTMLElement>()
const algorithmSelect = ref<HTMLSelectElement>()
const reached = ref(1)
const { data, loading, error, load, reset } = useLoad<Prediction>()
const catalog = useLoad<{ items: CatalogItem[] }>()
function loadCatalog() {
  return catalog.load('/api/algorithms')
}
const { busy: exporting, problem, perform } = useAction()
const { busy: generating, problem: reportError, perform: generate } = useAction()
const busy = computed(() => exporting.value || generating.value)

const steps = ['选择车型', '查看历史销量', '选择预测周期', '选择预测算法', '执行预测', '查看预测结果']
const params = computed(() => ({
  vehicle: vehicle.value.trim(),
  horizon: horizon.value,
  energy_type: session.energy,
  algorithm: algorithm.value,
}))
const algorithms = computed(() =>
  (catalog.data.value?.items ?? []).filter((item) => ['compare', 'single'].includes(item.kind)),
)
const peerAllowed = computed(() => horizon.value === 3 && session.energy === '新能源汽车')
const chosen = computed(() => algorithms.value.find((item) => item.name === algorithm.value))
const compareLink = computed(() => ({
  path: '/compare',
  query: { vehicle: vehicle.value.trim(), horizon: horizon.value },
}))
const display = computed(() => data.value && predictionSeries(data.value))
const calibrations = computed(() => {
  const info = data.value?.peer_inputs
  return info ? [info.fit, ...(info.validation ? [info.validation] : [])] : []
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
  if (algorithm.value === peerName && !peerAllowed.value)
    return '车群季节修正仅用于新能源汽车范围的 3 个月预测。请调整周期和能源范围或选择其他算法。'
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
    if (route.path === '/forecast') {
      algorithm.value = routeAlgorithm()
      recommendationPeriod.value = linkedPeriod()
      if (route.query.from === 'peer') void nextTick(() => algorithmSelect.value?.focus())
    }
  },
)
watch([vehicle, horizon, algorithm], () => {
  reset()
  problem.value = ''
  reportError.value = ''
})
watch(vehicle, () => (reached.value = 1))
watch(horizon, () => (reached.value = Math.max(reached.value, 3)))
watch(algorithm, () => (reached.value = 4))
void loadCatalog()

function checkedDigest() {
  const expected = historyData.value?.version_digest
  if (!expected) throw new Error('缺少数据版本，请刷新历史销量。')
  const fromComparison =
    route.query.digest &&
    route.query.vehicle === vehicle.value &&
    route.query.algorithm === algorithm.value
  if (
    fromComparison &&
    (route.query.digest !== expected || (route.query.energy && route.query.energy !== session.energy))
  )
    throw new Error('比较时的数据版本或能源范围已改变，请按当前条件重新比较或选择其他算法。')
  return expected
}
function generateReport() {
  if (blocked.value || !session.analyst) return
  return generate(async (signal) => {
    const input = params.value
    const report = await post<{ id: number }>('/api/forecast/reports', {
      ...input,
      expected_digest: checkedDigest(),
    })
    if (signal.aborted || params.value !== input) return
    if (!Number.isSafeInteger(report?.id) || report.id <= 0)
      throw new Error('未收到有效报告编号，请先到报告中心核对生成记录。')
    await router.push({ path: '/reports', query: { id: report.id } })
  })
}
function refreshHistory() {
  reset()
  reportError.value = ''
  return loadHistory()
}
async function run() {
  if (blocked.value) return
  problem.value = ''
  reportError.value = ''
  await load(async (signal) => {
    const expected = checkedDigest()
    const result = await api<Prediction>('/api/forecast' + query(params.value), { signal })
    if (result.version_digest !== expected) throw new Error('数据已更新，请刷新历史销量后重新预测。')
    return result
  })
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
        query({
          vehicle: vehicle.value.trim(),
          horizon: horizon.value,
          energy_type: session.energy,
          version_digest: data.value?.version_digest,
        }),
      vehicle.value.trim() + '_模型对比.' + ext,
      signal,
    ),
  )
}
</script>

<template>
  <div class="stack forecast">
    <section class="objective panel" aria-label="预测目标">
      <div>
        <h2>预测目标 · 车系月销量</h2>
        <p>销量反映已实现的需求。缺车、交付延迟和退订都可能让销量偏离真实购买意愿。</p>
        <p>打开多因素检验，查看政策、充电设施、价格和消费者关注度能否降低历史预测误差。</p>
        <details>
          <summary>怎样进一步衡量购车需求？</summary>
          <p>
            需按同一渠道、车型和月份记录新增订单、取消量、实际交付和未交付订单。若没有其他订单调整，净新增订单等于当月交付量加上月末与月初未交付订单的差额。还要结合缺货天数和等车时长判断供给限制。
          </p>
          <p>
            当前榜单未区分零售与批发，不能直接替代交付量。缺少可核验的订单与库存历史，本页只估计销量，不推算流失客户或未满足需求。
          </p>
        </details>
      </div>
      <button
        class="context-launch"
        id="openContextStudy"
        :disabled="!historyData || historyData.stale || busy || loading"
        aria-haspopup="dialog"
        @click="studyOpen = true"
      >
        <FlaskConical :size="17" />多因素检验<ArrowRight :size="15" />
      </button>
    </section>
    <ContextStudy
      v-if="studyOpen && historyData"
      :history="historyData"
      :horizon="horizon"
      @close="studyOpen = false"
    />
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
            <small>单位为辆</small>
          </header>
          <dl class="facts">
            <div>
              <dt>厂商</dt>
              <dd>{{ historyData.maker }}</dd>
            </div>
            <div>
              <dt>末月能源类型</dt>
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
          <select
            id="algorithmSelect"
            ref="algorithmSelect"
            v-model="algorithm"
            :disabled="busy"
            @change="recommendationPeriod = undefined"
          >
            <option value="auto">自动选择</option>
            <option
              v-for="item in algorithms"
              :key="item.name"
              :value="item.name"
              :disabled="!item.available || (item.name === peerName && !peerAllowed)"
            >
              {{ item.name }}{{ item.name === peerName ? '（新能源 3 个月）' : '' }} ·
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
        <p v-else-if="algorithm === peerName" class="note" id="peerMethod">
          实验模型。按至少 17
          个月连续记录筛选新能源车系，以去年同期车群变动的中位数修正本车最近三月加权销量。 需至少 10
          个合格车系，满 20 个月时可留出最近三个月检验。点击“执行预测”后生成结果。
        </p>
        <p v-else-if="chosen" class="note">{{ chosen.family }}模型，使用模型比较中的同一组参数。</p>
        <p v-if="recommendationPeriod && recommendationPeriod !== horizon" class="notice" id="oldPeriod">
          当前沿用 {{ recommendationPeriod }} 个月回测时选择的模型。尚未按
          {{ horizon }} 个月重新评选，可在下方重新运行滚动回测。
        </p>
        <button class="primary" id="forecastBtn" :disabled="blocked" type="submit">
          <ChartNoAxesCombined :size="16" />{{ loading ? '正在预测…' : '执行预测' }}
        </button>
        <template v-if="session.analyst">
          <button id="generateForecastReport" type="button" :disabled="blocked" @click="generateReport">
            <FileText :size="16" />{{ generating ? '正在生成报告…' : '生成预测报告' }}
          </button>
          <small
            >按当前设置生成报告，可在报告中心下载 PDF、Excel 和 Markdown。<template
              v-if="session.showcase"
              >临时演示结束前请导出。</template
            ></small
          >
          <p v-if="reportError" class="error" role="alert">{{ reportError }}</p>
          <button v-if="reportError" type="button" :disabled="busy || loading" @click="refreshHistory">
            刷新历史销量
          </button>
        </template>
        <p v-if="unavailable" class="notice">{{ unavailable }}</p>
      </form>
    </div>
    <Recommendation
      v-if="historyData"
      :vehicle="historyData.vehicle"
      :horizon="horizon"
      :digest="historyData.version_digest"
      :disabled="busy || loading"
      :model="algorithm"
      @choose="chooseRecommendation"
    />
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
          <small>车型 · {{ data.energy_type }}</small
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
        <details v-if="data.peer_inputs" class="panel" id="peerEvidence">
          <summary>车群依据与三个月修正系数</summary>
          <p class="note">
            每个车系以去年同期三个月分别除以前三月均值，比例限制在 0 到 2。 各月取车群中位数后向 1
            收缩一半。下表展示四位小数，计算使用未取整值。
          </p>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>用途</th>
                  <th>截止月</th>
                  <th>车系数</th>
                  <th>第 1 月</th>
                  <th>第 2 月</th>
                  <th>第 3 月</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in calibrations" :key="row.origin">
                  <td>{{ row === data.peer_inputs.fit ? '预测' : '留出验证' }}</td>
                  <td>{{ row.origin }}</td>
                  <td>{{ row.peers }}</td>
                  <td v-for="(m, i) in row.factors" :key="i">{{ m.toFixed(4) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p class="note">
            预测车群输入 SHA256
            <span class="mono" style="overflow-wrap: anywhere">{{
              data.peer_inputs.fit.sample_digest
            }}</span>
          </p>
        </details>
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
.objective {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 15px;
  padding: 17px 21px;
  background: #edf3ff;
  border-color: #d9e4ff;
  color: #213d75;
}
.objective h2 {
  font-size: 16px;
}
.objective p {
  font-size: 13px;
  margin-top: 3px;
  max-width: 80ch;
}
.objective details {
  font-size: 12px;
  margin-top: 5px;
}
.objective summary {
  color: #234fbf;
  width: fit-content;
}
.objective details[open] summary {
  margin-bottom: 6px;
}
.context-launch {
  background: white;
  color: #244ebc;
  border-color: #bfd0f5;
  align-self: center;
  padding-inline: 16px;
}
@media (max-width: 680px) {
  .objective {
    flex-direction: column;
    gap: 10px;
    padding: 14px;
  }
  .context-launch {
    width: 100%;
  }
}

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
  grid-template-columns: 1fr 1fr 0.85fr 1.35fr;
  border: none;
  gap: 0;
  background: var(--surface-2);
}
.history .facts > div {
  background: transparent;
  padding: 13px 16px;
}
.history .facts dd {
  font-size: 15px;
}
.history .stack {
  gap: 24px;
}
.history .section-head h2 {
  font-size: 18px;
}
@media (max-width: 1150px) {
  .history .facts {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .history .stack {
    gap: 15px;
  }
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
  background: #eef3ff;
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
  .setup {
    grid-row: 2;
  }
  .stepper {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 7px 10px;
  }
  .stepper li:not(.current) {
    background: transparent;
    padding: 0;
  }
  .stepper li:not(.current) span {
    position: absolute;
    clip-path: inset(50%);
    height: 1px;
    width: 1px;
    overflow: hidden;
  }
  .stepper li.current {
    padding: 6px;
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
