<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ArrowUpRight, ChevronRight, Search } from '@lucide/vue'
import { useVehicleSearch, type Vehicle } from '../api/market'
import { api, query } from '../api'
import { monthLabel } from '../api/terms'
import { fmt, pct, useLoad } from '../api/view'
import { useSession } from '../stores/session'
import Feedback from '../components/Feedback.vue'
import EnergyMix from '../components/EnergyMix.vue'
import LineChart from '../components/LineChart.vue'

defineOptions({ name: 'MarketView' })

interface Overview {
  total_sales: number
  latest_month: string | null
  latest_sales: number
  vehicle_count: number
  maker_count: number
  start_month?: string
  month_count: number
  scope_rows: number
  all_sales_rows: number
  all_energy_matched_rows: number
  all_energy_match_rate: number | null
  all_sales_start: string | null
  all_sales_end: string | null
  spec_rows: number
  all_sales_volume: number
  all_energy_matched_sales: number
  all_energy_weighted_rate: number | null
  nev_rows: number
  energy_unmatched_rows: number
  pending_verify_rows: number
  energy_unknown_rows: number
}
interface Monthly {
  labels: string[]
  values: number[]
}
interface Distribution {
  labels: string[]
  sales: number[]
  vehicles: number[]
}
interface Leader extends Vehicle {
  price_range: string
  sales: number
}

const session = useSession()
const analysis = useRoute().path === '/analysis'
const { energy } = session
const params = query({ energy_type: energy })
const { load, loading, error, data } = useLoad<{
  overview: Overview
  monthly: Monthly
  dist: Distribution
}>()
const {
  load: loadTop,
  loading: topLoading,
  error: topError,
  data: top,
} = useLoad<{ month: string; items: Leader[] }>()
const candidates = useVehicleSearch(energy)
const start = ref('')
const end = ref('')
const month = ref('')
const limit = ref(analysis ? 50 : 10)
const term = ref('')
const search = ref('')

function refresh() {
  return load(async (signal) => {
    const [overview, monthly, dist] = await Promise.all([
      api<Overview>('/api/overview' + params, { signal }),
      api<Monthly>('/api/monthly' + params, { signal }),
      api<Distribution>('/api/energy-distribution', { signal }),
    ])
    return { overview, monthly, dist }
  })
}
function refreshTop() {
  return loadTop('/api/top' + query({ month: month.value, energy_type: energy, limit: limit.value }))
}
function showScope() {
  document.getElementById('marketData')?.scrollIntoView({ block: 'start' })
}
function findVehicles() {
  return candidates.search(search.value)
}
const metrics = computed(() => data.value?.overview)
const period = ref(0)
const periods = [
  { value: 12, label: '近一年' },
  { value: 36, label: '近三年' },
  { value: 0, label: '全部' },
]
const leaderMax = computed(() => Math.max(1, ...(top.value?.items.map((row) => row.sales) || [])))
const range = computed(() => {
  const rows = data.value?.monthly
  const labels = rows?.labels || []
  let from = start.value ? labels.indexOf(start.value) : 0
  if (period.value && labels.length) {
    const cutoff = new Date(labels[labels.length - 1] + '-01T00:00:00Z')
    cutoff.setUTCMonth(cutoff.getUTCMonth() - period.value + 1)
    const boundary = cutoff.toISOString().slice(0, 7)
    from = labels.findIndex((m) => m >= boundary)
  }
  const to = end.value ? labels.indexOf(end.value) + 1 : labels.length
  const values = rows?.values.slice(from, to) || []
  return { labels: labels.slice(from, to), values, total: values.reduce((s, n) => s + n, 0) }
})
const leaders = computed(() => {
  const keyword = term.value.trim().toLowerCase()
  return (top.value?.items || [])
    .map((v, i) => ({ ...v, rank: i + 1 }))
    .filter((v) => [v.vehicle, v.maker, v.energy_type].some((s) => s.toLowerCase().includes(keyword)))
})
const makerGroups = computed(() => {
  const totals = new Map<string, number>()
  for (const row of top.value?.items || [])
    totals.set(row.maker, (totals.get(row.maker) || 0) + row.sales)
  return [...totals].sort((a, b) => b[1] - a[1])
})
const months = computed(() => data.value?.monthly.labels || [])
watch([month, limit], refreshTop, { immediate: true })
void refresh()
if (analysis) void findVehicles()
</script>

<template>
  <div class="stack">
    <Feedback :error="error" :loading="loading" :on-retry="refresh" />
    <template v-if="data && metrics">
      <section v-if="!analysis" class="market-hero" aria-label="当前筛选统计">
        <div class="hero-stats">
          <div class="hero-label">{{ energy }} <span></span> 样本累计销量</div>
          <div class="amount">
            <strong id="kpiTotal">{{ fmt(metrics.total_sales) }}</strong> 辆
          </div>
          <p v-if="metrics.latest_month">
            {{ metrics.start_month }} 至 {{ metrics.latest_month }}
            <span class="observed">{{ metrics.month_count }} 个观测月</span>
          </p>
          <p v-else>暂无数据</p>
          <dl>
            <div>
              <dt>末月销量 · 辆</dt>
              <dd id="kpiLatest">{{ fmt(metrics.latest_sales) }}</dd>
            </div>
            <div>
              <dt>车系数</dt>
              <dd id="kpiVehicles">{{ fmt(metrics.vehicle_count) }}</dd>
            </div>
            <div>
              <dt>厂商数</dt>
              <dd id="kpiMakers">{{ fmt(metrics.maker_count) }}</dd>
            </div>
          </dl>
        </div>
      </section>
      <div id="marketScope">
        <span
          >当前筛选命中 <b>{{ fmt(metrics.scope_rows) }}</b> 条销量记录</span
        >
        <span
          >全量能源识别覆盖率
          <b>{{
            metrics.all_energy_match_rate == null ? '暂无数据' : pct(metrics.all_energy_match_rate)
          }}</b>（{{ fmt(metrics.all_energy_matched_rows) }} /
          {{ fmt(metrics.all_sales_rows) }} 条）</span
        >
        <button class="link push" @click="showScope">数据概况 <ChevronRight :size="14" /></button>
      </div>
      <div class="market-plots">
        <section class="panel">
          <header class="section-head">
            <h2>月度销量走势</h2>
            <div v-if="!analysis" class="periods" role="group" aria-label="走势时间范围">
              <button
                v-for="choice in periods"
                :key="choice.value"
                :aria-pressed="period === choice.value"
                @click="period = choice.value"
              >
                {{ choice.label }}
              </button>
            </div>
            <div v-else class="toolbar compact-controls">
              <select v-model="start" aria-label="起始月份">
                <option value="">最早月份</option>
                <option v-for="m in months" :key="m" :disabled="!!end && m > end">{{ m }}</option>
              </select>
              至
              <select v-model="end" aria-label="结束月份">
                <option value="">最近月份</option>
                <option v-for="m in months" :key="m" :disabled="!!start && m < start">{{ m }}</option>
              </select>
            </div>
          </header>
          <LineChart
            id="monthlyChart"
            :labels="range.labels"
            :series="[{ name: energy, values: range.values }]"
          />
          <div class="section-head">
            <small>区间合计 {{ fmt(range.total) }} 辆 · {{ range.labels.length }} 个月</small>
            <RouterLink v-if="!analysis" to="/analysis">分月分析 <ArrowUpRight :size="14" /></RouterLink>
          </div>
        </section>
        <EnergyMix :distribution="data.dist" :expanded="analysis" />
      </div>
      <section id="marketData" class="panel stack" aria-labelledby="scopeHeading">
        <header class="section-head">
          <h2 id="scopeHeading">数据概况 <small>全部能源类型</small></h2>
          <RouterLink to="/quality">查看数据质量 <ArrowUpRight :size="14" /></RouterLink>
        </header>
        <dl class="scope-grid">
          <div class="span-period">
            <dt>数据覆盖周期</dt>
            <dd>
              {{
                metrics.all_sales_rows
                  ? monthLabel(metrics.all_sales_start) + ' — ' + monthLabel(metrics.all_sales_end)
                  : '暂无数据'
              }}
            </dd>
          </div>
          <div>
            <dt>有效销量记录</dt>
            <dd>{{ fmt(metrics.all_sales_rows) }} 条</dd>
          </div>
          <div>
            <dt>车辆配置</dt>
            <dd>{{ fmt(metrics.spec_rows) }} 款</dd>
          </div>
          <div>
            <dt>新能源销量样本</dt>
            <dd>{{ fmt(metrics.nev_rows) }} 条</dd>
          </div>
          <div>
            <dt>能源识别覆盖率</dt>
            <dd>
              {{ metrics.all_energy_match_rate == null ? '未评估' : pct(metrics.all_energy_match_rate) }}
            </dd>
            <small
              >{{ fmt(metrics.all_energy_matched_rows) }} / {{ fmt(metrics.all_sales_rows) }} 条</small
            >
          </div>
          <div>
            <dt>销量加权能源覆盖率</dt>
            <dd>
              {{
                metrics.all_energy_weighted_rate == null
                  ? '未评估'
                  : pct(metrics.all_energy_weighted_rate)
              }}
            </dd>
            <small
              >{{ fmt(metrics.all_energy_matched_sales) }} /
              {{ fmt(metrics.all_sales_volume) }} 辆</small
            >
          </div>
        </dl>
        <div class="scope-note">
          <span>待核验</span>
          <span>未匹配 {{ fmt(metrics.energy_unmatched_rows) }} 条</span>
          <span>多种能源 {{ fmt(metrics.pending_verify_rows) }} 条</span>
          <span>未知类别 {{ fmt(metrics.energy_unknown_rows) }} 条</span>
        </div>
        <details>
          <summary>数据来源与统计口径</summary>
          <p>
            按月汇总车系及所属厂商的销量，以车辆配置辅助识别能源类型。销量用于近似观察需求，反映样本内市场变化。原始统计口径未确认，无法区分零售与批发，也无法代表全国市场总量。
          </p>
          <p>
            能源识别覆盖率按销量记录条数计算，销量加权覆盖率按已识别记录的销量占全部样本销量的比例计算。以上统计不受当前能源筛选影响。
          </p>
        </details>
      </section>
      <section class="panel">
        <header class="section-head">
          <h2>
            车型销量排行 <span class="tag">{{ top?.month || month || '末月' }}</span>
          </h2>
          <div class="toolbar">
            <select v-if="analysis" aria-label="榜单月份" v-model="month">
              <option value="">最近月份</option>
              <option v-for="m in [...months].reverse()" :key="m">{{ m }}</option>
            </select>
            <select v-if="analysis" aria-label="榜单长度" v-model="limit">
              <option v-for="n in [10, 20, 50]" :key="n" :value="n">前 {{ n }} 名</option>
            </select>
            <input
              type="search"
              id="topSearchInput"
              v-model="term"
              placeholder="搜索车型或厂商"
              aria-label="搜索榜单"
            />
          </div>
        </header>
        <Feedback
          :error="topError"
          :loading="topLoading"
          :empty="!leaders.length"
          :on-retry="refreshTop"
        />
        <div class="table-wrap" v-if="leaders.length">
          <table>
            <thead>
              <tr>
                <th>排名</th>
                <th>车系</th>
                <th>厂商</th>
                <th>能源类别</th>
                <th v-if="analysis">售价（万元）</th>
                <th class="num">销量（辆）</th>
                <th v-if="session.analyst">操作</th>
              </tr>
            </thead>
            <tbody id="topTable">
              <tr v-for="v in leaders" :key="v.rank">
                <td>
                  <span class="rank" :class="{ high: v.rank <= 3 }">{{ v.rank }}</span>
                </td>
                <td>
                  <b>{{ v.vehicle }}</b>
                </td>
                <td>{{ v.maker }}</td>
                <td>
                  <span class="tag">{{ v.energy_type }}</span>
                </td>
                <td v-if="analysis">{{ v.price_range }}</td>
                <td class="num">
                  <div class="sales-bar">
                    <i :style="{ width: (100 * v.sales) / leaderMax + '%' }"></i
                    ><b>{{ fmt(v.sales) }}</b>
                  </div>
                </td>
                <td v-if="session.analyst">
                  <span v-if="v.ambiguous" class="muted"
                    >同名车系 · 编号 {{ v.vehicle_id || '缺失' }}，请核对厂商和编号</span
                  >
                  <RouterLink v-else :to="{ path: '/forecast', query: { vehicle: v.vehicle } }"
                    >预测 <ChevronRight :size="14"
                  /></RouterLink>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <details v-if="analysis && makerGroups.length" class="makers">
          <summary>按厂商汇总本月榜内 {{ top?.items.length }} 条记录</summary>
          <p class="muted">仅汇总所选榜单长度内的车系，未纳入榜外车型，厂商样本不受榜内文字搜索影响。</p>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>榜内顺序</th>
                  <th>厂商</th>
                  <th class="num">榜内销量合计（辆）</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="([name, sales], i) in makerGroups" :key="name">
                  <td>{{ i + 1 }}</td>
                  <td>{{ name }}</td>
                  <td class="num">{{ fmt(sales) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </details>
      </section>
      <section v-if="analysis" class="panel">
        <header class="section-head">
          <h2>车系检索</h2>
          <form class="toolbar" @submit.prevent="findVehicles">
            <input type="search" v-model="search" aria-label="查找车系" placeholder="输入车系" />
            <button><Search :size="15" />检索</button>
          </form>
        </header>
        <p class="muted">按当前能源范围和全部月份统计，按累计销量排序，最多列出 120 条。</p>
        <Feedback
          :loading="candidates.loading.value"
          :error="candidates.error.value"
          :empty="!candidates.data.value?.items.length"
          :on-retry="findVehicles"
        />
        <div class="table-wrap" v-if="candidates.data.value?.items.length">
          <table>
            <thead>
              <tr>
                <th>车系</th>
                <th>厂商</th>
                <th>能源类别</th>
                <th>累计销量</th>
                <th>末月</th>
                <th>末月销量</th>
                <th v-if="session.analyst">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(v, i) in candidates.data.value.items" :key="i">
                <td>{{ v.vehicle }}</td>
                <td>{{ v.maker }}</td>
                <td>{{ v.energy_type }}</td>
                <td>{{ fmt(v.total_sales) }}</td>
                <td>{{ v.latest_month }}</td>
                <td>{{ fmt(v.latest_sales) }}</td>
                <td v-if="session.analyst">
                  <span v-if="v.ambiguous" class="muted"
                    >同名车系 · 编号 {{ v.vehicle_id || '缺失' }}，请核对厂商和编号</span
                  >
                  <RouterLink v-else :to="{ path: '/compare', query: { vehicle: v.vehicle } }"
                    >模型比较</RouterLink
                  >
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>
  </div>
</template>

<style scoped>
#marketData {
  scroll-margin-top: 85px;
}
#scopeHeading small {
  margin-left: 8px;
  font-weight: 450;
}
.scope-grid {
  display: grid;
  grid-template-columns: 1.7fr repeat(3, 1fr) 1.17fr 1.52fr;
  gap: 16px;
}
.scope-grid dd {
  font-size: 17px;
  font-weight: 590;
}
.scope-note {
  display: flex;
  gap: 6px 24px;
  flex-wrap: wrap;
  padding: 12px 0;
  border-block: 1px solid var(--line);
  font-size: 13px;
}
.scope-note span:first-child {
  color: #965308;
  font-weight: 600;
}
#marketData details p {
  font-size: 13px;
  line-height: 1.9;
  color: var(--muted);
}
@media (max-width: 1350px) {
  .scope-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
@media (max-width: 650px) {
  .scope-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .scope-grid dd {
    font-size: 15px;
  }
  .scope-note {
    display: grid;
    grid-template-columns: 1fr 1fr;
  }
}

.market-hero {
  background: #092b32;
  position: relative;
  isolation: isolate;
  overflow: hidden;
  border-radius: 18px;
  color: white;
  box-shadow: 0 4px 12px #0a323510;
}
.market-hero::before {
  content: '';
  position: absolute;
  inset: 0 0 0 auto;
  width: min(66%, 860px);
  background: url('../assets/market-ev.webp') center / cover no-repeat;
  mask-image: linear-gradient(to right, transparent, #000 32%);
  z-index: -2;
}
.hero-stats {
  padding: 25px clamp(24px, 3vw, 46px);
  width: 53%;
}
.hero-label {
  display: flex;
  gap: 9px;
  align-items: center;
  letter-spacing: 0.045em;
  color: #c8e6e5;
  font-weight: 520;
  font-size: 13px;
}
.hero-label span {
  height: 3px;
  width: 3px;
  border-radius: 50%;
  background: #67dec8;
}
.amount {
  display: flex;
  align-items: baseline;
  gap: 10px;
  color: #cbedea;
  font-size: 15px;
}
.amount strong {
  font-weight: 600;
  letter-spacing: -0.05em;
  font-size: clamp(36px, 3.3vw, 52px);
  line-height: 1.26;
  color: white;
  margin: 4px 0;
}
.hero-stats p {
  font-size: 12px;
  color: #acd0d0;
}
.observed::before {
  content: ' · ';
}
.hero-stats dl {
  display: flex;
  margin-top: 19px;
  gap: clamp(14px, 2vw, 34px);
}
.hero-stats dl div + div {
  border-left: 1px solid #ffffff30;
  padding-left: clamp(14px, 2vw, 34px);
}
.hero-stats dt {
  color: #afcbce;
  margin: 0;
}
.hero-stats dd {
  font-size: clamp(17px, 1.45vw, 23px);
  font-weight: 580;
  letter-spacing: -0.025em;
}
.market-plots {
  display: grid;
  grid-template-columns: minmax(0, 1.44fr) minmax(412px, 1fr);
  gap: 18px;
}
#marketScope {
  display: flex;
  align-items: center;
  gap: 5px 18px;
  flex-wrap: wrap;
  font-size: 13px;
  color: var(--muted);
  padding: 0 4px;
}
#marketScope b {
  color: var(--ink);
}
#marketScope button {
  font-weight: 550;
}
.periods {
  display: inline-flex;
  gap: 2px;
  padding: 3px;
  background: #f0f4f5;
  border-radius: 8px;
}
.periods button {
  min-height: 26px;
  font-size: 12px;
  padding: 3px 10px;
  border: 0;
  background: transparent;
  color: var(--muted);
  border-radius: 6px;
}
.periods button[aria-pressed='true'] {
  box-shadow: 0 1px 4px #102c381c;
  background: #fff;
  color: var(--blue);
  font-weight: 650;
}
.sales-bar {
  position: relative;
  isolation: isolate;
  padding: 3px 7px;
  min-width: 90px;
}
.sales-bar i {
  position: absolute;
  right: 0;
  inset-block: 0;
  z-index: -1;
  background: #e2f5f0;
  border-radius: 4px;
}
.rank {
  display: inline-grid;
  place-items: center;
  border-radius: 6px;
  width: 25px;
  height: 25px;
  color: #607088;
}
.rank.high {
  background: #dcf4ee;
  color: #086b62;
  font-weight: 650;
}
.makers {
  margin-top: 16px;
}
@media (max-width: 1150px) and (min-width: 1001px), (max-width: 900px) {
  .market-plots {
    grid-template-columns: minmax(0, 1fr);
  }
}
@media (max-width: 810px) {
  .market-hero::before {
    background-size: contain;
    background-position: right top;
    width: 65%;
    aspect-ratio: 3;
    mask-image:
      linear-gradient(to right, transparent, #000 30%), linear-gradient(to bottom, #000 82%, transparent);
    mask-composite: intersect;
  }
  .hero-stats {
    width: 100%;
    padding: 18px 20px;
  }
  .hero-stats dl {
    margin-top: 22px;
  }
}
@media (max-width: 620px) {
  .market-hero::before {
    width: 75%;
    top: 2px;
    right: -8%;
    mask-image:
      linear-gradient(to right, transparent, #000 37%),
      linear-gradient(to bottom, transparent, #000 10%, #000 82%, transparent);
    mask-composite: intersect;
  }
  .hero-label {
    font-size: 11px;
    gap: 5px;
    max-width: 52%;
    letter-spacing: 0;
  }
  .amount {
    font-size: 12px;
    gap: 4px;
  }
  .amount strong {
    font-size: clamp(23px, 6vw, 32px);
    margin: 9px 0;
  }
  .hero-stats {
    padding: 16px;
  }
  .hero-stats p {
    font-size: 11px;
    max-width: 50%;
  }
  .hero-stats dl {
    border-top: 1px solid #ffffff25;
    padding-top: 10px;
    margin-top: 12px;
    gap: 0;
  }
  .hero-stats dl div {
    flex: 1;
  }
  .hero-stats dl div:first-child {
    flex: 1.4;
  }
  .hero-stats dl div + div {
    padding-left: 14px;
    border-left: none;
  }
  #marketScope {
    font-size: 12px;
    display: grid;
    grid-template-columns: 1fr auto;
    column-gap: 4px;
  }
  #marketScope span + span {
    grid-row: 2;
    grid-column: span 2;
  }
  #marketScope button {
    min-height: 26px;
    padding: 2px;
  }
  .observed {
    display: block;
  }
  .observed::before {
    content: none;
  }
  .periods button {
    padding-inline: 7px;
  }
}
</style>
