<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Play, RotateCcw } from '@lucide/vue'
import { api } from '../api'
import { researchLabel, type Overview, type Score } from '../api/research'
import { fmt, pct, signed, useLoad } from '../api/view'
import Feedback from './Feedback.vue'
import LineChart from './LineChart.vue'

const props = defineProps<{
  archive: Overview & { version_digest: string }
  releaseId: number | null
  mode: 'multi' | 'scenario'
}>()

type Value = number | null
type ScenarioKey = 'conservative' | 'base' | 'optimistic'
interface Point {
  month: string
  actual: Value
  stage_one: number
  stage_two: number
  teacher_one: number
  teacher_two: number
  source: string
}
interface Vehicle {
  vehicle: string
  maker: string
  archive_id: number | null
  book: string
  history: { month: string; actual: number }[]
  forecast: Point[]
  scores: Score[]
  ablation: {
    origins: number
    months: number
    count: number
    changed: number
    improved: number
    worsened: number
    naive_mae: number
    regression_mae: number
    adjusted_mae: number
  }
  capacity: {
    month: string | null
    digest: string | null
    configs: { row: number; name: string; energy: string; start: string; kwh: number }[]
    kwh_min: Value
    kwh_median: Value
    kwh_max: Value
  }
}
interface Power {
  sales: number
  gwh: Value
}
interface Scenario extends Power {
  key: ScenarioKey
  name: string
  change_pct: number
  monthly: (Power & { month: string })[]
  points: (Power & { month: string; vehicle: string; forecast_sales: number; kwh: Value })[]
}
interface Comparison {
  as_of: string
  horizon: number
  months: string[]
  vehicles: Vehicle[]
  scenarios: Scenario[]
  version: string
  version_key: string
  version_digest: string
  release_id: number | null
  supplement_hash: string
  protocol: string
  assumptions: string
}

const scenarios = computed(() => props.mode === 'scenario')
const books = computed(() => props.archive.books.filter((b) => b.kind === 'rolling'))
const groups = computed(() =>
  [...new Set(books.value.map((b) => b.vehicle))].map((name) => ({
    name,
    editions: books.value.filter((b) => b.vehicle === name),
  })),
)
const names = ref<string[]>([])
const edition = ref<Record<string, string>>({})
const horizon = ref(6)
const gate = ref(0.25)
const change = ref(10)
const choice = ref<ScenarioKey>('base')
const stage = ref<'stage_one' | 'stage_two'>('stage_two')
const { data, loading, error, load, reset } = useLoad<Comparison>()
const selected = computed(() =>
  books.value.filter((b) => names.value.includes(b.vehicle) && b.key === edition.value[b.vehicle]),
)
const notice = computed(() => {
  const list = selected.value
  if (list.length < 2) return '请至少选择两个车系。'
  if (list.some((b) => b.cutoff !== list[0].cutoff || b.count !== list[0].count))
    return '所选档案的训练月份不一致，请切换档案。'
  if (list.some((b) => b.forecasts < horizon.value)) return '所选档案的共同预测月份不足，请缩短周期。'
  return ''
})
const params = computed(() => ({
  books: selected.value.map((b) => b.key),
  release_id: props.releaseId,
  gate: gate.value,
  horizon: horizon.value,
  change_pct: scenarios.value ? change.value : 10,
}))
function restore() {
  names.value = groups.value.map((g) => g.name)
  edition.value = Object.fromEntries(
    groups.value.map(({ name, editions }) => [
      name,
      (editions.find((b) => b.builtin) ?? editions[0]).key,
    ]),
  )
  gate.value = 0.25
  horizon.value = 6
  change.value = 10
  stage.value = 'stage_two'
  choice.value = 'base'
  reset()
}
watch(() => props.archive, restore, { immediate: true })
watch([params, () => props.mode], reset, { flush: 'sync' })

function run() {
  if (notice.value || loading.value) return
  return load(async (signal) => {
    const result = await api<Comparison>('/api/research/comparison', {
      method: 'POST',
      body: JSON.stringify(params.value),
      signal,
    })
    if (
      result.version_key !== props.archive.version_key ||
      result.version_digest !== props.archive.version_digest ||
      result.supplement_hash !== props.archive.digest ||
      result.release_id !== props.releaseId
    ) {
      throw new Error('数据版本或补充资料已变化，请刷新研究档案后重新运行。')
    }
    return result
  })
}
const cars = computed(() => data.value?.vehicles ?? [])
const colors = ['#0b877e', '#416ac0', '#b5610b', '#8c59b9']
const labels = computed(() => [
  ...(cars.value[0]?.history.map((r) => r.month) ?? []),
  ...(data.value?.months ?? []),
])
const series = computed(() =>
  cars.value.flatMap((car, index) => {
    const color = colors[index]
    const observed = car.history.map((r) => r.actual)
    return [
      {
        name: car.vehicle + ' 实绩',
        values: [...observed, ...car.forecast.map((p) => p.actual)],
        color,
      },
      {
        name: car.vehicle + ' 预测',
        values: [
          ...Array(observed.length - 1).fill(null),
          observed.at(-1),
          ...car.forecast.map((p) => p[stage.value]),
        ],
        color,
        dash: true,
        anchor: observed.length - 1,
      },
    ]
  }),
)
const forecastRows = computed(() =>
  data.value?.months.flatMap((month, i) =>
    cars.value.map((v) => ({ vehicle: v.vehicle, ...v.forecast[i], month })),
  ),
)
const scores = computed(() =>
  cars.value.flatMap((v) => v.scores.map((s) => ({ vehicle: v.vehicle, ...s }))),
)
const sample = computed(() => cars.value[0]?.ablation)
const noChange = computed(() => cars.value.filter((v) => !v.ablation.changed).map((v) => v.vehicle))
const percentage = (n?: Value) => pct(n == null ? null : n * 100)
const powerSeries = computed(
  () =>
    data.value?.scenarios.map((s) => ({
      name: s.name,
      values: s.monthly.map((p) => p.gwh),
      dash: true,
    })) ?? [],
)
const detail = computed(() => data.value?.scenarios.find((s) => s.key === choice.value))
const missing = computed(() =>
  cars.value.filter((v) => v.capacity.kwh_min == null).map((v) => v.vehicle),
)
const capacityNames = { conservative: '最小值', base: '中位数', optimistic: '最大值' }
</script>

<template>
  <div class="stack" :id="scenarios ? 'scenarioResearch' : 'multiResearch'">
    <form class="panel stack" @submit.prevent="run">
      <header class="section-head">
        <h2>{{ scenarios ? '电池需求情景' : '多车型预测对比' }}</h2>
        <small>{{ selected.length }} 个车系 · {{ archive.version }}</small>
      </header>
      <fieldset class="choices">
        <legend>研究车系</legend>
        <div v-for="g in groups" :key="g.name">
          <label>
            <input v-model="names" type="checkbox" name="researchBook" :value="g.name" />
            {{ g.name }}
          </label>
          <select
            v-if="g.editions.length > 1"
            :aria-label="g.name + '的研究档案'"
            v-model="edition[g.name]"
            :disabled="!names.includes(g.name)"
          >
            <option v-for="b in g.editions" :key="b.key" :value="b.key">
              {{ b.builtin ? '基准样本' : '档案 #' + b.archive_id }} · 截至 {{ b.cutoff }}
            </option>
          </select>
        </div>
      </fieldset>
      <div class="toolbar controls">
        <label
          >预测周期
          <select id="researchHorizon" v-model.number="horizon">
            <option v-for="h in [1, 3, 6]" :key="h" :value="h">{{ h }} 个月</option>
          </select>
        </label>
        <label
          >特征修正系数
          <input
            id="researchGate"
            v-model.number="gate"
            type="number"
            min="0"
            max="1"
            step="any"
            required
          />
        </label>
        <label v-if="scenarios"
          >销量浮动幅度（±%）
          <input
            id="scenarioChange"
            v-model.number="change"
            type="number"
            min="0"
            max="100"
            step="any"
            required
          />
        </label>
        <button class="primary" id="runResearchComparison" :disabled="loading || !!notice" type="submit">
          <Play :size="15" />{{ loading ? '正在计算…' : scenarios ? '计算三种情景' : '运行车型对比' }}
        </button>
        <button type="button" @click="restore"><RotateCcw :size="15" />重置</button>
      </div>
      <p v-if="notice" role="status" class="notice">{{ notice }}</p>
      <p v-else class="note">
        各车系使用截至 {{ selected[0]?.cutoff }} 的 {{ selected[0]?.count }} 个月销量档案。修正系数为 0
        时关闭外部特征。
        <template v-if="scenarios">销量浮动和容量取值都是情景假设，电量仅覆盖选中的车系。</template>
        <template v-else>市场版本和补充资料用于核对后到实绩。</template>
      </p>
    </form>
    <Feedback :error="error" :loading="loading" :on-retry="run" label="正在核对档案并计算各车系预测…" />
    <template v-if="data">
      <template v-if="!scenarios">
        <section class="panel stack">
          <header class="section-head">
            <h2>
              实绩与样本外预测<small>截至 {{ data.as_of }} 训练 · 辆</small>
            </h2>
            <div class="segmented" role="group" aria-label="预测方法">
              <button :aria-pressed="stage === 'stage_one'" @click="stage = 'stage_one'">
                销量回归
              </button>
              <button :aria-pressed="stage === 'stage_two'" @click="stage = 'stage_two'">
                特征修正
              </button>
            </div>
          </header>
          <LineChart id="multiChart" :labels="labels" :series="series" />
          <p class="note">
            实线为销量实绩，虚线为从 {{ data.months[0] }} 起的
            {{ stage === 'stage_two' ? '特征修正' : '销量回归' }}预测。预测期内已发布的实绩仅用于核对。
          </p>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>月份</th>
                  <th>车系</th>
                  <th>后到实绩</th>
                  <th>销量回归</th>
                  <th>特征修正</th>
                  <th>对照销量预测</th>
                  <th>对照修正预测</th>
                  <th>核对状态</th>
                </tr>
              </thead>
              <tbody id="multiPoints">
                <tr v-for="r in forecastRows" :key="r.month + r.vehicle">
                  <td>{{ r.month }}</td>
                  <td>{{ r.vehicle }}</td>
                  <td>{{ fmt(r.actual) }}</td>
                  <td>{{ fmt(r.stage_one, 2) }}</td>
                  <td>{{ fmt(r.stage_two, 2) }}</td>
                  <td>{{ fmt(r.teacher_one, 2) }}</td>
                  <td>{{ fmt(r.teacher_two, 2) }}</td>
                  <td>{{ researchLabel(r.source) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
        <section v-if="sample" class="panel stack">
          <h2>
            特征修正是否有效<small>{{ data.horizon }} 个月窗口 · 平均绝对误差（辆）</small>
          </h2>
          <p class="note">
            各车使用相同的 {{ sample.origins }} 个预测起点，覆盖 {{ sample.months }} 个目标月份。每车
            {{ sample.count }} 个误差点，重叠月份重复计分。以“上月值保持不变”为朴素基线。
          </p>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>车系</th>
                  <th>上月值 MAE</th>
                  <th>销量回归 MAE</th>
                  <th>特征修正 MAE</th>
                  <th>预测值改变</th>
                  <th>绝对误差减小</th>
                  <th>绝对误差增大</th>
                </tr>
              </thead>
              <tbody id="multiAblation">
                <tr v-for="{ vehicle, ablation: a } in cars" :key="vehicle">
                  <td>{{ vehicle }}</td>
                  <td>{{ fmt(a.naive_mae) }}</td>
                  <td>{{ fmt(a.regression_mae) }}</td>
                  <td>{{ fmt(a.adjusted_mae) }}</td>
                  <td>{{ a.changed }} / {{ a.count }}</td>
                  <td>{{ a.improved }}</td>
                  <td>{{ a.worsened }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p class="note">
            后三列逐点比较修正前后的预测及绝对误差，差值不超过百万分之一辆视作相同。仅在同一车系内比较
            MAE，历史得分无法保证未来效果。
          </p>
          <p v-if="noChange.length" class="notice">
            {{ noChange.join('、') }}
            在本窗口修正前后的回测值相同。请结合系数与信号可用月份判断，当前回测无法证明特征带来改善。
          </p>
        </section>
        <section class="panel stack">
          <h2>
            历史滚动误差<small>{{ data.horizon }} 个月完整预测路径</small>
          </h2>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>车系</th>
                  <th>方法</th>
                  <th>点数</th>
                  <th>MAE（辆）</th>
                  <th>RMSE（辆）</th>
                  <th>sMAPE</th>
                  <th>WAPE</th>
                  <th>平均偏差（辆）</th>
                </tr>
              </thead>
              <tbody id="multiScores">
                <tr v-for="s in scores" :key="s.vehicle + s.name">
                  <td>{{ s.vehicle }}</td>
                  <td>{{ s.name }}</td>
                  <td>{{ s.count }}</td>
                  <td>{{ fmt(s.mae) }}</td>
                  <td>{{ fmt(s.rmse) }}</td>
                  <td>{{ percentage(s.smape) }}</td>
                  <td>{{ percentage(s.wape) }}</td>
                  <td>{{ fmt(s.bias) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <small
            >每条完整路径的每一步计一个误差点，同一月份可能重复。偏差为预测减实绩。跨车型对比时可参考百分比误差，减少销量规模差异的影响。</small
          >
        </section>
      </template>
      <template v-else>
        <section class="panel stack">
          <header class="section-head">
            <h2>
              样本电量需求<small>{{ data.months[0] }} 至 {{ data.months.at(-1) }} · GWh</small>
            </h2>
            <span class="tag">{{ data.vehicles.length }} 个车系</span>
          </header>
          <p v-if="missing.length" class="notice" role="status">
            {{ missing.join('、') }} 缺少容量依据，无法计算样本合计电量。
          </p>
          <LineChart v-else id="scenarioChart" :labels="data.months" :series="powerSeries" unit="GWh" />
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>情景</th>
                  <th>销量调整</th>
                  <th>单车容量取值</th>
                  <th>累计销量（辆）</th>
                  <th>总电量（GWh）</th>
                </tr>
              </thead>
              <tbody id="scenarioTotals">
                <tr v-for="s in data.scenarios" :key="s.key">
                  <td>{{ s.name }}</td>
                  <td>{{ signed(s.change_pct) }}</td>
                  <td>{{ capacityNames[s.key] }}</td>
                  <td>{{ fmt(s.sales, 2) }}</td>
                  <td>{{ fmt(s.gwh, 6) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p class="note">{{ data.assumptions }}</p>
        </section>
        <section v-if="detail" class="panel stack">
          <header class="section-head">
            <h2>逐月电量测算</h2>
            <select v-model="choice" id="scenarioChoice" aria-label="查看情景明细">
              <option v-for="s in data.scenarios" :key="s.key" :value="s.key">{{ s.name }}情景</option>
            </select>
          </header>
          <p class="note">
            情景销量（辆）= 特征修正预测 ×（1 + 销量调整比例）。需求电量（GWh）= 情景销量 ×
            单车容量（kWh）÷ 1,000,000。合计按未取整预测计算。
          </p>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>月份</th>
                  <th>车系</th>
                  <th>预测销量（辆）</th>
                  <th>情景销量（辆）</th>
                  <th>单车容量（kWh）</th>
                  <th>需求电量（GWh）</th>
                </tr>
              </thead>
              <tbody id="scenarioPoints">
                <tr v-for="r in detail.points" :key="r.month + r.vehicle">
                  <td>{{ r.month }}</td>
                  <td>{{ r.vehicle }}</td>
                  <td>{{ fmt(r.forecast_sales, 2) }}</td>
                  <td>{{ fmt(r.sales, 2) }}</td>
                  <td>{{ fmt(r.kwh) }}</td>
                  <td>{{ fmt(r.gwh, 6) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
        <section class="panel stack">
          <h2>单车容量依据<small>kWh</small></h2>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>车系</th>
                  <th>依据月</th>
                  <th>配置数</th>
                  <th>最小值</th>
                  <th>中位数</th>
                  <th>最大值</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="v in cars" :key="v.vehicle">
                  <td>{{ v.vehicle }}</td>
                  <td>{{ v.capacity.month || '—' }}</td>
                  <td>{{ v.capacity.configs.length }}</td>
                  <td>{{ fmt(v.capacity.kwh_min) }}</td>
                  <td>{{ fmt(v.capacity.kwh_median) }}</td>
                  <td>{{ fmt(v.capacity.kwh_max) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <small
            >依据月取所选市场版本内各车系截至
            {{ data.as_of }} 的最近观测月。容量相同的配置仅计一次，避免用款型数量代替销售权重。</small
          >
          <details v-for="v in cars" :key="v.book">
            <summary>{{ v.vehicle }} · {{ v.capacity.configs.length }} 条配置</summary>
            <div v-if="v.capacity.configs.length" class="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>原始行</th>
                    <th>配置</th>
                    <th>动力类型</th>
                    <th>上市月</th>
                    <th>容量（kWh）</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="c in v.capacity.configs" :key="c.row">
                    <td>{{ c.row }}</td>
                    <td>{{ c.name }}</td>
                    <td>{{ c.energy }}</td>
                    <td>{{ c.start }}</td>
                    <td>{{ fmt(c.kwh) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <small v-else>未找到可用容量记录。</small>
          </details>
        </section>
      </template>
      <details class="panel">
        <summary>研究口径与数据来源</summary>
        <p class="note">{{ data.protocol }}</p>
        <p>
          {{ data.version }} · {{ data.release_id ? '补充资料 #' + data.release_id : '基准补充资料' }}
        </p>
        <p>
          市场版本校验值 · <code>{{ data.version_digest }}</code>
        </p>
        <p>
          补充资料校验值 · <code>{{ data.supplement_hash }}</code>
        </p>
        <p v-if="scenarios">
          配置来源校验值 ·
          <code>{{ cars.find((c) => c.capacity.digest)?.capacity.digest || '未记录' }}</code>
        </p>
        <p v-for="v in cars" :key="v.book">
          {{ v.vehicle }} · {{ v.maker }} · {{ v.archive_id ? '档案 #' + v.archive_id : '基准样本' }} ·
          <code>{{ v.book }}</code>
        </p>
      </details>
    </template>
  </div>
</template>

<style scoped>
.choices {
  display: flex;
  gap: 6px 22px;
  flex-wrap: wrap;
  border: 0;
  margin: 0;
  padding: 0;
}
.choices legend {
  color: var(--muted);
  font-size: 12px;
}
.choices > div {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  min-width: 0;
  gap: 6px;
}
.controls label {
  width: 145px;
}
.controls input {
  width: 100%;
}
@media (max-width: 600px) {
  .controls > label,
  .controls > button,
  .choices > div {
    flex: 1 1 44%;
  }
}
</style>
