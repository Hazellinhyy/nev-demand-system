<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ArrowUpRight, ChevronRight, Search } from '@lucide/vue'
import { useVehicleSearch, type Vehicle } from '../api/market'
import { api, query } from '../api'
import { fmt, pct, useLoad } from '../api/view'
import { useSession } from '../stores/session'
import Feedback from '../components/Feedback.vue'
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
  energy_matched_ratio: number
  source_digest: string
  version_digest: string
  version: string
  spec_revision: string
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
function findVehicles() {
  return candidates.search(search.value)
}
const metrics = computed(() => data.value?.overview)
const bars = computed(() => {
  const d = data.value?.dist
  if (!d) return []
  const max = Math.max(1, ...d.sales)
  return d.labels.map((label, i) => ({
    label,
    sales: d.sales[i],
    count: d.vehicles[i],
    ratio: (100 * d.sales[i]) / max,
  }))
})
const range = computed(() => {
  const rows = data.value?.monthly
  const labels = rows?.labels || []
  const from = start.value ? labels.indexOf(start.value) : 0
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
      <div v-if="!analysis" class="kpis">
        <div class="kpi hero">
          <small>样本累计销量 · 辆</small>
          <strong id="kpiTotal">{{ fmt(metrics.total_sales) }}</strong>
          <span>{{ metrics.start_month || '—' }} 至 {{ metrics.latest_month || '—' }}</span>
        </div>
        <div class="kpi">
          <small>末月销量 · 辆</small>
          <strong id="kpiLatest">{{ fmt(metrics.latest_sales) }}</strong>
          <span>{{ metrics.latest_month || '暂无样本' }}</span>
        </div>
        <div class="kpi">
          <small>车系数</small>
          <strong id="kpiVehicles">{{ fmt(metrics.vehicle_count) }}</strong>
          <span>{{ energy }}</span>
        </div>
        <div class="kpi">
          <small>厂商数</small>
          <strong id="kpiMakers">{{ fmt(metrics.maker_count) }}</strong>
          <span>覆盖 {{ metrics.month_count }} 个月</span>
        </div>
      </div>
      <div class="market-plots">
        <section class="panel">
          <header class="section-head">
            <h2>月度销量走势</h2>
            <span v-if="!analysis" class="tag">{{ metrics.month_count }} 个月</span>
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
        <section class="panel" id="energyBars">
          <header class="section-head">
            <h2>能源结构</h2>
            <small>全部能源 · 累计销量</small>
          </header>
          <div class="bars">
            <div
              class="bar"
              v-for="item in bars.slice(0, analysis ? bars.length : 7)"
              :key="item.label"
              :title="item.label + ' · ' + fmt(item.count) + ' 个车系'"
            >
              <span>{{ item.label }}</span>
              <div><b :style="{ width: item.ratio + '%' }"></b></div>
              <strong>{{ fmt(item.sales) }}</strong>
            </div>
            <Feedback :empty="!bars.length" />
          </div>
        </section>
      </div>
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
                  <b>{{ fmt(v.sales) }}</b>
                </td>
                <td v-if="session.analyst">
                  <RouterLink :to="{ path: '/forecast', query: { vehicle: v.vehicle } }"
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
                  <RouterLink :to="{ path: '/compare', query: { vehicle: v.vehicle } }"
                    >算法对比</RouterLink
                  >
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
      <section class="panel stack">
        <header class="section-head">
          <h2>数据范围</h2>
          <RouterLink to="/quality">质量看板 <ArrowUpRight :size="14" /></RouterLink>
        </header>
        <p>{{ metrics.version }} · 按当前能源筛选的匹配率 {{ pct(metrics.energy_matched_ratio) }}</p>
        <p class="muted">
          销量原文件摘要 {{ metrics.source_digest }} · 版本摘要
          {{ metrics.version_digest?.slice(0, 12) || '—' }} · 参数版本
          {{ metrics.spec_revision || 'baseline' }}。销量用于近似观测需求，样本不能代表全国市场总量。
        </p>
        <div v-if="session.analyst" class="toolbar">
          <RouterLink to="/forecast">销量预测</RouterLink
          ><RouterLink to="/compare">多模型对比</RouterLink
          ><RouterLink to="/research">教师数据与需求预测</RouterLink>
        </div>
        <p v-else-if="session.user" class="notice">
          当前账号为只读用户，可在<RouterLink to="/reports">报告中心</RouterLink>查阅已发布实验。
        </p>
        <p v-else class="muted">
          访客可查看市场数据和质量信息。<button class="link" @click="session.authOpen = true">
            登录</button
          >后可按角色使用预测工具及报告中心。
        </p>
      </section>
    </template>
  </div>
</template>

<style scoped>
.market-plots {
  display: grid;
  grid-template-columns: minmax(0, 1.8fr) minmax(315px, 1fr);
  gap: 18px;
}
.bar {
  display: grid;
  grid-template-columns: minmax(76px, auto) minmax(40px, 1fr) 85px;
  gap: 9px;
  align-items: center;
  min-height: 38px;
  font-size: 12px;
}
.bar span {
  white-space: nowrap;
  text-overflow: ellipsis;
  overflow: hidden;
  max-width: 130px;
}
.bar strong {
  text-align: right;
  font-size: 13px;
  font-weight: 600;
}
.bar div,
.bar b {
  height: 7px;
  border-radius: 6px;
  display: block;
  background: #eaf0f8;
}
.bar b {
  background: #3186c6;
}
.bar:nth-child(even) b {
  background: #118d7f;
}
.bars {
  margin-top: 15px;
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
  background: #e5f0ff;
  color: #1c56bf;
  font-weight: 650;
}
.makers {
  margin-top: 16px;
}
@media (max-width: 1080px) {
  .market-plots {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 420px) {
  .bar {
    grid-template-columns: 1fr 30% 79px;
  }
  .bar span {
    max-width: 94px;
  }
}
</style>
