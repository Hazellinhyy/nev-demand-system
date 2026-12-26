<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ArrowDownToLine } from '@lucide/vue'
import { api, download } from '../api'
import { versionTitle } from '../api/terms'
import { peerName, type Scoring } from '../api/validation'
import { fmt, pct, useAction, useLoad } from '../api/view'
import { useSession } from '../stores/session'
import AdminPagination from './AdminPagination.vue'
import Feedback from './Feedback.vue'
import LineChart from './LineChart.vue'

const labels = {
  peer: peerName,
  weighted: '季节修正加权均值',
  stable: '稳健推荐',
  average: '三个月移动平均',
}
type Method = keyof typeof labels
const methods = Object.keys(labels) as Method[]
interface Scores {
  paired: number
  points: number
  wins: number
  ties: number
  losses: number
  scores: Record<Method, Scoring>
}
interface Replay {
  windows: (Scores & { origin: string; months: string[]; eligible: number })[]
  summary: Scores
}
interface Study {
  algorithm: string
  parameters: {
    energy_type: string
    horizon: number
    min_months: number
    min_peers: number
    weights: number[]
    ratio_cap: number
    seasonal_weight: number
  }
  historical: Replay & {
    records: { origin: string; actual: number[]; predictions: Record<Method, number[]> }[]
  }
  additional: Replay
  pending: {
    version: string
    calibration: { origin: string; peers: number; factors: number[] }
    months: string[]
    records: { vehicle: string; maker: string; peer: number[] }[]
  }
}
const session = useSession()
const path = '/api/forecast/recommendation/windows?study=peer'
const { data, load, loading, error } = useLoad<Study>()
const { perform, busy, problem } = useAction()
const fetchStudy = () =>
  load(async (signal) => {
    const study = await api<Study>(path, { signal })
    if (
      study.algorithm !== labels.peer ||
      !study.historical?.windows.length ||
      !study.additional?.windows.length ||
      !study.pending?.records.length
    )
      throw new Error('车群研究档案不完整，请核对服务版本与归档文件。')
    return study
  })
function toggle(event: Event) {
  if ((event.target as HTMLDetailsElement).open && !data.value && !loading.value) void fetchStudy()
}
const save = () => perform((signal) => download(path, '车群季节修正复核.json', signal))
const sections = computed(() =>
  data.value
    ? [
        { title: '九期滚动回放', id: 'peerScores', replay: data.value.historical },
        { title: '补充回放 · 已知实绩，单独计分', id: 'peerAdditional', replay: data.value.additional },
      ]
    : [],
)
const baseline = ref<Exclude<Method, 'peer'>>('weighted')
const windows = computed(() => data.value?.historical.windows ?? [])
const lowerCount = (key: Method) =>
  windows.value.filter((w) => w.scores.peer.mae < w.scores[key].mae).length
const history = computed(() => data.value?.historical.summary)
// 以未取整的逐车误差合并，避免对分母不同的窗口 MAE 做简单平均。
const sensitivity = computed(() => {
  const rows = data.value?.historical.records ?? []
  const seasons = new Set(windows.value.map((w) => w.origin.slice(5)))
  return [...seasons].map((month) => {
    const others = rows.filter((r) => r.origin.slice(5) !== month)
    const points = others.reduce((n, r) => n + r.actual.length, 0)
    const mae = (key: Method) =>
      others.reduce(
        (total, r) => r.actual.reduce((sum, v, i) => sum + Math.abs(r.predictions[key][i] - v), total),
        0,
      ) / points
    return { month: Number(month), samples: others.length, peer: mae('peer'), weighted: mae('weighted') }
  })
})
const relativeChange = computed(() => {
  const scores = history.value?.scores
  if (!scores || !scores.weighted.mae) return ''
  const change = (scores.peer.mae / scores.weighted.mae - 1) * 100
  if (!change) return '，两者持平'
  return `，车群模型的合并误差${change < 0 ? '低' : '高'} ${fmt(Math.abs(change), 2)}%`
})
const pending = computed(() => data.value?.pending)
const params = computed(() => data.value?.parameters)
const chart = computed(() => ({
  labels: windows.value.map((w) => w.origin),
  series: (['peer', baseline.value] as Method[]).map((key, i) => ({
    name: labels[key],
    values: windows.value.map((w) => w.scores[key].mae),
    dash: i === 1,
  })),
}))
const query = ref('')
const page = ref(1)
const size = ref(10)
const normalize = (text: string) => text.normalize('NFKC').toLowerCase().replace(/\s/g, '')
const records = computed(() => {
  const q = normalize(query.value)
  return (pending.value?.records ?? []).filter(
    (r) => normalize(r.vehicle).includes(q) || normalize(r.maker).includes(q),
  )
})
const visible = computed(() =>
  records.value.slice((page.value - 1) * size.value, page.value * size.value),
)
watch([query, size], () => (page.value = 1))
</script>

<template>
  <details id="peerStudy" class="panel" @toggle="toggle">
    <summary>车群季节修正 · 九期回放与封存预测</summary>
    <Feedback :loading="loading" :error="error" :on-retry="fetchStudy" />
    <div v-if="data && history && pending && params" class="stack peer">
      <header class="section-head">
        <div>
          <h2>车群的季节变化能否改善单车预测？</h2>
          <p class="note">
            在已知结果上探索新方法。相较固定加权，同时改变季节信息来源和修正权重，差异不能单独归因于车群。固定档案独立于当前筛选，原推荐规则不变。
          </p>
        </div>
        <button id="peerDownload" type="button" :disabled="busy" @click="save">
          <ArrowDownToLine :size="15" />下载完整 JSON
        </button>
      </header>
      <Feedback :error="problem" />
      <p id="peerFinding" class="notice">
        九期合并 MAE 为 <strong>{{ fmt(history.scores.peer.mae) }} 辆</strong>，季节修正加权均值为
        {{ fmt(history.scores.weighted.mae) }} 辆{{ relativeChange }}。逐期看，车群模型仅在
        <strong>{{ windows.length }} 期中的 {{ lowerCount('weighted') }} 期</strong>
        误差更低，不能据此推断普遍改善。
      </p>
      <section v-if="sensitivity.length > 1">
        <p id="peerSensitivity" class="note">
          结果对起点月份敏感。逐组剔除同月起点后，以下为其余车系与起点组合的合并 MAE。误差越低越好。
        </p>
        <div class="table-wrap">
          <table aria-labelledby="peerSensitivity">
            <thead>
              <tr>
                <th>剔除起点</th>
                <th class="num">剩余组合</th>
                <th class="num">车群修正（辆）</th>
                <th class="num">固定加权（辆）</th>
              </tr>
            </thead>
            <tbody id="peerExclusions">
              <tr v-for="r in sensitivity" :key="r.month">
                <td>每年 {{ r.month }} 月</td>
                <td class="num">{{ fmt(r.samples) }}</td>
                <td class="num">{{ fmt(r.peer, 3) }}</td>
                <td class="num">{{ fmt(r.weighted, 3) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
      <details id="peerFormula">
        <summary>计算公式与适用条件</summary>
        <p>
          预测销量 = 本车近三月加权均值 × 对应月份修正系数。近三月从早到晚的权重为
          {{ params.weights.join('、') }}，加权和除以 {{ params.weights.reduce((a, b) => a + b, 0) }}。
        </p>
        <p>
          将训练截止月向前移一年作为基准月。每个车系用基准月后各月销量分别除以截至基准月的近三月均值，
          舍去分母为零的车系，将比值限制在 0 至
          {{ params.ratio_cap }}。逐月取车群中位数，修正系数 = 1 + {{ params.seasonal_weight }} ×（中位数
          − 1）。
        </p>
        <p class="note">
          仅限{{ params.energy_type }}，一次预测
          {{ params.horizon }} 个月。车系身份须明确，截止月有记录且连续至少
          {{ params.min_months }} 个月，标定车群至少
          {{ params.min_peers }} 个车系。各期只用当时截止月及以前的销量记录重新标定。
        </p>
      </details>
      <section v-for="{ title, replay, id } in sections" :key="id" class="stack block">
        <h3>
          {{ title }} · {{ replay.windows[0].months[0] }} 至 {{ replay.windows.at(-1)?.months.at(-1) }}
        </h3>
        <p class="note">
          {{ fmt(replay.windows.reduce((total, w) => total + w.eligible, 0)) }} 个入组车系与起点组合中，
          {{ fmt(replay.summary.paired) }} 个有完整实绩且所有方法均可配对，共
          {{ fmt(replay.summary.points) }} 个车系月。
          同一车系可跨期出现，以下展示四种方法，指标越低越好。
        </p>
        <div class="table-wrap">
          <table :aria-label="title">
            <thead>
              <tr>
                <th>方法</th>
                <th class="num">MAE（辆）</th>
                <th class="num">RMSE（辆）</th>
                <th class="num">MAPE</th>
                <th class="num">sMAPE</th>
                <th class="num">WAPE</th>
              </tr>
            </thead>
            <tbody :id="id">
              <tr v-for="m in methods" :key="m" :class="{ highlight: m === 'peer' }">
                <td>{{ labels[m] }}</td>
                <td class="num">{{ fmt(replay.summary.scores[m].mae) }}</td>
                <td class="num">{{ fmt(replay.summary.scores[m].rmse) }}</td>
                <td class="num">{{ pct(replay.summary.scores[m].mape) }}</td>
                <td class="num">{{ pct(replay.summary.scores[m].smape) }}</td>
                <td class="num">{{ pct(replay.summary.scores[m].wape) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p class="note">
          逐个组合与季节修正加权均值比较，车群模型三个月总绝对误差更低
          {{ fmt(replay.summary.wins) }} 个，持平 {{ fmt(replay.summary.ties) }} 个，更高
          {{ fmt(replay.summary.losses) }} 个。
        </p>
        <template v-if="id === 'peerScores'">
          <p class="note">
            合并指标按全部配对车系月计算。MAPE 排除零销量月，低销量会放大百分比。WAPE
            为总绝对误差除以总实绩。
          </p>
          <div class="section-head">
            <div>
              <h3>逐期 MAE <small>横轴为训练截止月</small></h3>
              <span class="note" id="peerComparison" role="status">
                车群模型有 {{ lowerCount(baseline) }} 期的 MAE 低于{{ labels[baseline] }}
              </span>
            </div>
            <label
              >对照方法
              <select id="peerComparator" v-model="baseline">
                <option v-for="m in methods.slice(1)" :key="m" :value="m">{{ labels[m] }}</option>
              </select>
            </label>
          </div>
          <LineChart id="peerChart" v-bind="chart" />
          <div class="table-wrap">
            <table aria-label="各期 MAE 差异">
              <thead>
                <tr>
                  <th>预测月份</th>
                  <th class="num">配对车系</th>
                  <th class="num">车群季节修正（辆）</th>
                  <th class="num">{{ labels[baseline] }}（辆）</th>
                  <th class="num">车群模型误差</th>
                </tr>
              </thead>
              <tbody id="peerWindows">
                <tr v-for="w in windows" :key="w.origin">
                  <td>{{ w.months[0] }} 至 {{ w.months.at(-1) }}</td>
                  <td class="num">{{ w.paired }}</td>
                  <td class="num">{{ fmt(w.scores.peer.mae) }}</td>
                  <td class="num">{{ fmt(w.scores[baseline].mae) }}</td>
                  <td class="num">
                    <span v-if="w.scores.peer.mae === w.scores[baseline].mae" class="tag">持平</span>
                    <span v-else-if="w.scores.peer.mae < w.scores[baseline].mae" class="tag good">
                      低 {{ fmt(w.scores[baseline].mae - w.scores.peer.mae) }} 辆
                    </span>
                    <span v-else class="tag warn"
                      >高 {{ fmt(w.scores.peer.mae - w.scores[baseline].mae) }} 辆</span
                    >
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </template>
      </section>
      <section class="stack block">
        <header class="section-head">
          <h3>{{ pending.calibration.origin }} 封存预测 · {{ pending.records.length }} 个车系</h3>
          <span class="tag warn">待核对实绩 · 不计分</span>
        </header>
        <p class="note">
          封存版本 {{ pending.version.slice(0, 12) }}，按 {{ pending.calibration.peers }} 个车系标定。
          三个月系数依次为 {{ pending.calibration.factors.map((v) => v.toFixed(4)).join('、') }}。
          表中均为预测销量，最多显示三位小数，完整精度见 JSON。
        </p>
        <div class="toolbar">
          <label
            >查找封存预测
            <input id="peerQuery" v-model="query" type="search" placeholder="输入车系或厂商" />
          </label>
          <button type="button" :disabled="!query" @click="query = ''">清空检索</button>
          <span class="note" role="status">匹配 {{ records.length }} 个车系</span>
        </div>
        <Feedback :empty="!records.length" empty-text="封存名单中没有匹配车系，请更换关键词。" />
        <template v-if="records.length">
          <div class="table-wrap">
            <table aria-label="封存三个月销量预测">
              <thead>
                <tr>
                  <th>车系</th>
                  <th>厂商</th>
                  <th v-for="m in pending.months" :key="m" class="num">{{ m }} 预测（辆）</th>
                </tr>
              </thead>
              <tbody id="peerRecords">
                <tr v-for="r in visible" :key="r.vehicle">
                  <td>{{ r.vehicle }}</td>
                  <td>{{ r.maker }}</td>
                  <td v-for="(value, i) in r.peer" :key="i" class="num">{{ fmt(value) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <AdminPagination
            :total="records.length"
            :page="page"
            :disabled="false"
            v-model:page-size="size"
            :sizes="[10, 20, 50]"
            @go="page = $event"
          />
        </template>
        <p v-if="session.energy === '新能源汽车'" class="note">
          <RouterLink
            id="peerTrial"
            :to="{
              path: '/forecast',
              query: { algorithm: data.algorithm, horizon: params.horizon, vehicle: 'Model Y' },
            }"
          >
            用当前版本试算 Model Y →
          </RouterLink>
          使用{{ versionTitle(session.version) }}（截至
          {{ session.cutoff }}）重新计算，结果可能与封存预测不同。
        </p>
      </section>
    </div>
  </details>
</template>
<style scoped>
.peer {
  margin-top: 16px;
  gap: 16px;
}
.block {
  border-top: 1px solid var(--line);
  padding-top: 18px;
  gap: 10px;
}
.highlight {
  font-weight: 600;
  background: #edf7f5;
}
#peerFormula p {
  margin-top: 8px;
}
.peer small {
  font-weight: 400;
}
</style>
