<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ChartNoAxesCombined, Check } from '@lucide/vue'
import { api, query } from '../api'
import { holdoutMethods, peerName, type Holdout } from '../api/validation'
import ValidationTable from './ValidationTable.vue'
import { fmt, pct, useLoad } from '../api/view'
import { useSession } from '../stores/session'
import Feedback from './Feedback.vue'
import LineChart from './LineChart.vue'
import SortTh from './SortTh.vue'

defineOptions({ name: 'ModelRecommendation' })
type Metric = 'mae' | 'rmse' | 'mape' | 'smape'
interface Point {
  fold: number
  train_start: string
  train_end: string
  month: string
  actual: number
  predicted: number
  error: number
}
type Result = Record<Metric, number | null> & {
  algorithm: string
  status: string
  reason: string | null
  points: Point[]
}
interface Period {
  holdout: Holdout
  horizon: number
  folds: number
  metric: Metric
  volatility_pct: number | null
  seasonality: number | null
  best_algorithm: string | null
  recommended_algorithm: string | null
  recommendation_note: string
  reason: string
  results: Result[]
}
interface Advice {
  vehicle: string
  stale: boolean
  horizon: number
  version_digest: string
  history_months: number
  volatility_pct: number | null
  seasonality: number | null
  reason: string
  algorithm: string | null
  protocol: string
  periods: Period[]
}
const props = defineProps<{
  vehicle: string
  horizon: number
  digest: string
  compare?: boolean
  disabled?: boolean
  model?: string
}>()
const emit = defineEmits<{ choose: [name: string] }>()
const session = useSession()
const { data, loading, load, reset, error } = useLoad<Advice>()
const metric = ref<Metric>('rmse')
const order = ref<'asc' | 'desc'>('asc')
const period = ref(props.horizon)
const selected = ref('')
const selectedPeriod = computed(() => data.value?.periods.find((p) => p.horizon === period.value))
const columns: [Metric, string][] = [
  ['mae', 'MAE（辆）'],
  ['rmse', 'RMSE（辆）'],
  ['mape', 'MAPE'],
  ['smape', 'sMAPE'],
]
const rows = computed(() =>
  [...(selectedPeriod.value?.results || [])].sort((a, b) => {
    const x = a[metric.value],
      y = b[metric.value]
    if (x == null || y == null) return Number(x == null) - Number(y == null)
    return (x - y) * (order.value === 'asc' ? 1 : -1)
  }),
)
const active = computed(() => rows.value.find((r) => r.algorithm === selected.value))
const points = computed(() => active.value?.points || [])
const chart = computed(() => ({
  labels: points.value.map((p) => p.month),
  series: [
    { name: '实际销量', values: points.value.map((p) => p.actual) },
    { name: '滚动预测', dash: true, values: points.value.map((p) => p.predicted) },
  ],
}))
const holdout = computed(() => selectedPeriod.value?.holdout)
const availableMethods = computed(() =>
  holdoutMethods.filter(([key]) => holdout.value?.predictions[key]?.length),
)
const picked = ref('')
watch(
  () => props.model,
  (m) => {
    if (m !== picked.value) picked.value = ''
  },
)
function sort(field: string) {
  order.value = field === metric.value && order.value === 'asc' ? 'desc' : 'asc'
  metric.value = field as Metric
}
watch(
  () => [props.vehicle, props.horizon, props.digest],
  () => {
    reset()
    picked.value = ''
  },
)
watch(selectedPeriod, (p) => {
  metric.value = p?.metric || 'rmse'
  order.value = 'asc'
  selected.value = p?.recommended_algorithm || p?.results.find((r) => r.points.length)?.algorithm || ''
})
async function run() {
  if (loading.value) return
  period.value = props.horizon
  picked.value = ''
  await load(async (signal) => {
    const d = await api<Advice>(
      '/api/forecast/recommendation' +
        query({ vehicle: props.vehicle, horizon: props.horizon, energy_type: session.energy }),
      { signal },
    )
    if (d.version_digest !== props.digest) throw new Error('数据已更新，请刷新页面与历史样本再计算。')
    return d
  })
}
function choose(name: string) {
  picked.value = name
  emit('choose', name)
  document.getElementById('algorithmSelect')?.focus()
}
</script>
<template>
  <section class="stack panel" id="recommendation">
    <header class="section-head">
      <div>
        <h2>{{ compare ? '多周期滚动回测' : '智能模型推荐' }}<small>1 / 3 / 6 / 12 个月</small></h2>
        <p class="note">
          按时间逐折扩充训练样本，用后续真实销量验证。单次留出与滚动回测的结果可能不同。
        </p>
      </div>
      <button type="button" id="recommendBtn" @click="run" :disabled="loading || disabled">
        <ChartNoAxesCombined :size="16" />
        {{ loading ? '正在回测…' : data ? '重新回测' : '运行滚动回测' }}
      </button>
    </header>
    <Feedback
      :loading="loading"
      :error="error"
      :on-retry="run"
      label="正在逐折训练候选模型，首次运行可能需要数十秒…"
    />
    <template v-if="data && selectedPeriod">
      <div class="section-head advice">
        <div>
          <small>{{ data.vehicle }} · {{ data.horizon }} 个月预测</small>
          <h2>{{ data.algorithm ? '推荐 ' + data.algorithm : '暂无可用推荐' }}</h2>
          <p class="note">{{ data.reason }}</p>
        </div>
        <template v-if="data.algorithm">
          <RouterLink
            v-if="compare"
            class="button primary"
            :to="{
              path: '/forecast',
              query: {
                vehicle: data.vehicle,
                algorithm: data.algorithm,
                horizon: data.horizon,
                digest: data.version_digest,
                energy: session.energy,
                from: 'rolling',
              },
            }"
            >用 {{ data.horizon }} 个月推荐模型预测</RouterLink
          >
          <button
            v-else
            id="useRecommendation"
            class="primary"
            :disabled="disabled"
            @click="choose(data.algorithm)"
          >
            <Check :size="15" />{{
              picked ? '已选用，返回设置' : '采用 ' + data.horizon + ' 个月推荐模型'
            }}
          </button>
        </template>
      </div>
      <p class="note">
        完整连续样本 {{ data.history_months }} 个月 · 销量变异系数 {{ pct(data.volatility_pct) }} · 相隔
        12 个月相关系数 {{ fmt(data.seasonality) }}。样本过短或无法计算时显示“—”。
      </p>
      <div class="periods" aria-label="滚动验证周期">
        <button
          v-for="p in data.periods"
          :key="p.horizon"
          :aria-pressed="p.horizon === period"
          @click="period = p.horizon"
        >
          <small>{{ p.horizon }} 个月 · {{ p.folds }} 折</small
          ><b>{{ p.recommended_algorithm || '暂无可比模型' }}</b>
        </button>
      </div>
      <p class="note">
        下表展示 {{ period }} 个月滚动验证。<template v-if="period !== data.horizon"
          >{{ selectedPeriod.reason }}{{ selectedPeriod.recommendation_note }}</template
        >
        选择上方周期卡片只切换回测明细，推荐仍按预测设置中的周期计算。
      </p>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>算法</th>
              <th>运行状态</th>
              <SortTh
                v-for="[key, label] in columns"
                :key="key"
                :label="label"
                :field="key"
                :sort="metric"
                :order="order"
                numeric
                @select="sort"
              />
              <th>核对</th>
            </tr>
          </thead>
          <tbody id="rollingResults">
            <tr v-for="r in rows" :key="r.algorithm">
              <td>
                {{ r.algorithm }}
                <span v-if="r.algorithm === selectedPeriod.recommended_algorithm" class="tag good"
                  >稳健推荐</span
                >
                <span v-if="r.algorithm === selectedPeriod.best_algorithm" class="tag">误差最低</span>
              </td>
              <td class="wrap">
                {{ r.status }} <small v-if="r.reason">{{ r.reason }}</small>
              </td>
              <td class="num">{{ fmt(r.mae) }}</td>
              <td class="num">{{ fmt(r.rmse) }}</td>
              <td class="num">{{ pct(r.mape) }}</td>
              <td class="num">{{ pct(r.smape) }}</td>
              <td>
                <button
                  v-if="r.points.length"
                  class="link"
                  :aria-pressed="selected === r.algorithm"
                  @click="selected = r.algorithm"
                >
                  查看曲线</button
                ><template v-else>—</template>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <template v-if="points.length">
        <h2>{{ selected }}<small>选模期滚动预测与实际销量 · 辆</small></h2>
        <LineChart id="rollingChart" v-bind="chart" />
        <details>
          <summary>各折训练范围和逐月误差 · {{ points.length }} 条</summary>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>折次</th>
                  <th>训练区间</th>
                  <th>验证月份</th>
                  <th>实际销量</th>
                  <th>预测销量</th>
                  <th>预测 − 实际（辆）</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="point in points" :key="point.month">
                  <td>{{ point.fold }}</td>
                  <td>{{ point.train_start }} 至 {{ point.train_end }}</td>
                  <td>{{ point.month }}</td>
                  <td>{{ fmt(point.actual) }}</td>
                  <td>{{ fmt(point.predicted) }}</td>
                  <td>{{ fmt(point.error) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </details>
      </template>
      <section v-if="holdout" class="stack independent" id="independentCheck">
        <h2>
          独立留出检验 <small>检验滚动选模方法 · {{ period }} 个月</small>
        </h2>
        <template v-if="holdout.metrics && holdout.algorithm">
          <p class="note">
            回到 {{ holdout.train_end }}，只用当时及此前的销量完成 {{ holdout.folds }} 折选模，选出
            <b>{{ holdout.algorithm }}</b>。下表比较随后 {{ holdout.months[0] }} 至
            {{ holdout.months.at(-1) }} 的实绩。此处的选择与使用完整历史的当前推荐可能不同。
          </p>
          <ValidationTable id="holdoutScores" :values="holdout.metrics" />
          <p v-if="holdout.algorithm === '季节修正加权均值' && holdout.metrics.weighted" class="note">
            该起点滚动选模恰好选中加权对照，两行结果相同。
          </p>
          <p v-if="holdout.weighted_note" class="note">{{ holdout.weighted_note }}</p>
          <div v-if="holdout.peer_count" class="toolbar">
            <p class="note">
              实验模型「{{ peerName }}」使用截至 {{ holdout.train_end }} 的
              {{ holdout.peer_count }}
              个车系估计季节变化。该方法在已知实绩后设计，仅作历史回放，不参与上方滚动选模。
            </p>
            <RouterLink
              v-if="!data.stale && !disabled"
              id="tryPeer"
              class="button"
              :to="{
                path: '/forecast',
                query: {
                  vehicle: data.vehicle,
                  algorithm: peerName,
                  horizon: 3,
                  energy: session.energy,
                  digest: data.version_digest,
                  from: 'peer',
                },
              }"
              >试用车群模型预测 3 个月</RouterLink
            >
          </div>
          <p class="note" v-else-if="holdout.peer_note">{{ holdout.peer_note }}</p>
          <p class="note">
            MAE 柱越短，平均绝对误差越小。仅检验一个历史起点，不能推断长期表现。MAPE 跳过实绩为零的月份。
          </p>
          <details>
            <summary>检验期逐月对照 · 单位为辆</summary>
            <div class="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>月份</th>
                    <th class="num">实绩</th>
                    <th v-for="[k, label] in availableMethods" :key="k" class="num">{{ label }}</th>
                  </tr>
                </thead>
                <tbody id="holdoutMonths">
                  <tr v-for="(month, i) in holdout.months" :key="month">
                    <td>{{ month }}</td>
                    <td class="num">{{ fmt(holdout.actual[i]) }}</td>
                    <td v-for="[k] in availableMethods" :key="k" class="num">
                      {{ fmt(holdout.predictions[k]?.[i]) }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </details>
        </template>
        <p v-else class="note">{{ holdout.reason }}</p>
      </section>
      <details>
        <summary>回测规则与推荐依据</summary>
        <p class="note">{{ data.protocol }}</p>
        <p class="note">
          季节修正加权均值对最近三个月从远到近赋予 1、2、3
          的权重。按去年同期相对当时前三月均值的比例修正，比例限 0 到 2，仅采用变化的 33%。不足 15
          个月或去年基数为零时只用近期加权均值。
        </p>
      </details>
    </template>
  </section>
</template>
<style scoped>
.independent {
  border-top: 1px solid var(--line);
  padding-top: 18px;
}
.advice {
  border-left: 3px solid var(--teal);
  background: var(--surface-2);
  padding: 16px;
}
.advice > div {
  flex: 1 1 320px;
}
.periods {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}
.periods button {
  display: grid;
  text-align: left;
  justify-content: start;
  gap: 4px;
  white-space: normal;
  overflow-wrap: anywhere;
}
.periods button[aria-pressed='true'] {
  border-color: var(--teal);
  color: var(--teal);
  background: #eff9f6;
}
@media (max-width: 800px) {
  .periods {
    grid-template-columns: 1fr 1fr;
  }
}
</style>
