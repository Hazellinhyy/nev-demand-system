<script setup lang="ts">
import { computed, ref, useId } from 'vue'
import {
  ArrowUpRight,
  ChevronRight,
  CarFront,
  Factory,
  ChartColumn,
  CalendarDays,
  Database,
} from '@lucide/vue'
import { vehicleLink } from '../api/vehicle'
import { useMarket } from '../composables/useMarket'
import MonthlyTable from '../components/MonthlyTable.vue'
import { monthLabel } from '../api/terms'
import { dateTime, fmt, marketShare, pct, signed } from '../api/view'
import { useSession } from '../stores/session'
import DataFreshness from '../components/DataFreshness.vue'
import EnergyMix from '../components/EnergyMix.vue'
import Feedback from '../components/Feedback.vue'
import LineChart from '../components/LineChart.vue'
import RankBars from '../components/RankBars.vue'
import ScopeBar from '../components/ScopeBar.vue'
import ViewToggle from '../components/ViewToggle.vue'

defineOptions({ name: 'MarketOverview' })

const session = useSession()
const trendView = ref<'chart' | 'table'>('chart')
const {
  data,
  waiting,
  loading,
  error,
  refresh,
  appliedQuery,
  preset,
  start,
  end,
  maker,
  vehicle,
  months,
  makers,
  scope,
  monthly,
  distribution,
  trend,
} = useMarket()
const kpis = computed(() => data.value?.kpis)
const meta = computed(() => data.value?.meta)
const profile = computed(() => data.value?.profile)
const period = computed(() => {
  const s = scope.value
  if (!s?.start_month) return '暂无数据'
  return s.start_month === s.end_month ? monthLabel(s.start_month) : s.start_month + ' 至 ' + s.end_month
})
const updatedAt = computed(() =>
  meta.value?.updated_at ? dateTime(meta.value.updated_at) : '暂无在线记录',
)

const average = computed(() => {
  const total = kpis.value?.total_sales
  const count = scope.value?.months
  return total != null && count ? total / count : null
})
const peak = computed(() =>
  monthly.value.length ? monthly.value.reduce((a, b) => (a.sales >= b.sales ? a : b)) : null,
)
function analysisLink(tab = 'monthly', name = vehicle.value, manufacturer = maker.value) {
  return {
    path: '/analysis',
    query: { ...appliedQuery(), vehicle: name || undefined, maker: manufacturer || undefined, tab },
  }
}
function filterMaker(name: string) {
  maker.value = name
  document.getElementById('marketFilters')?.scrollIntoView({ block: 'start' })
}

function forecastLink(name: string) {
  return { path: '/forecast', query: { vehicle: name } }
}
// 只画最近一段连续观测，避免在缺月处连线。累计值包含此前有记录的月份。
const fillId = useId()
const miniTrends = computed(() => {
  const values = trend.value.series[0].values
  const recent = values.slice(-24)
  const continuous = recent.slice(recent.lastIndexOf(null) + 1) as number[]
  let running = (kpis.value?.total_sales ?? 0) - continuous.reduce((sum, n) => sum + n, 0)
  return [
    { key: 'latest', points: continuous },
    { key: 'total', points: continuous.map((n) => (running += n)) },
  ].map(({ key, points }) => {
    const low = Math.min(...points)
    const range = Math.max(...points) - low
    const path = points
      .map((v, i) => {
        const x = 2 + (96 * i) / Math.max(1, points.length - 1)
        const y = range ? 39 - (34 * (v - low)) / range : 22
        return (i ? 'L' : 'M') + x.toFixed(2) + ',' + y.toFixed(2)
      })
      .join(' ')
    return {
      key,
      path: points.length > 1 ? path : '',
      title:
        '最近 ' + points.length + ' 个连续月的' + (key === 'latest' ? '销量走势' : '区间累计销量走势'),
    }
  })
})
const counts = computed(() => [
  {
    id: 'kpiVehicles',
    label: '车系数量',
    unit: '个',
    icon: CarFront,
    value: kpis.value?.vehicle_count,
    leaders: data.value?.top_vehicles ?? [],
  },
  {
    id: 'kpiMakers',
    label: '厂商数量',
    unit: '家',
    icon: Factory,
    value: kpis.value?.maker_count,
    leaders: data.value?.top_makers ?? [],
  },
])
function showData() {
  const details = document.getElementById('marketData') as HTMLDetailsElement | null
  if (!details) return
  details.open = true
  details.scrollIntoView({ block: 'start' })
}
</script>

<template>
  <div class="stack overview">
    <ScopeBar
      v-if="!waiting"
      v-model:preset="preset"
      v-model:start="start"
      v-model:end="end"
      v-model:maker="maker"
      v-model:vehicle="vehicle"
      :months="months"
      :makers="makers"
    />
    <DataFreshness v-if="data" />
    <Feedback :error="error" :loading="loading" :on-retry="refresh" label="正在汇总市场指标…" />
    <template v-if="data && kpis && scope && meta && profile">
      <section v-if="!scope.rows" class="panel empty-state" role="status">
        <h2>当前筛选条件下没有销量记录</h2>
        <p class="note">请调整时间、能源类型、厂商或车型，也可重置筛选条件。</p>
      </section>
      <template v-else>
        <dl class="indicators" aria-label="关键指标">
          <div v-for="item in miniTrends" :key="item.key" class="panel indicator" :class="item.key">
            <dt v-if="item.key === 'latest'">
              <CalendarDays :size="16" />{{
                kpis.latest_month ? monthLabel(kpis.latest_month) + '销量' : '最新月份销量'
              }}
            </dt>
            <dt v-else><ChartColumn :size="16" />样本累计销量</dt>
            <dd class="reading">
              <b v-if="item.key === 'latest'" id="kpiLatest">{{ fmt(kpis.latest_sales) }}</b>
              <b v-else id="kpiTotal">{{ fmt(kpis.total_sales) }}</b>
              <small>辆</small>
              <svg
                v-if="item.path"
                class="mini"
                viewBox="0 0 100 46"
                role="img"
                :aria-label="item.title"
              >
                <title>{{ item.title }}</title>
                <defs>
                  <linearGradient :id="fillId + item.key" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stop-color="currentColor" stop-opacity=".24" />
                    <stop offset="100%" stop-color="currentColor" stop-opacity="0" />
                  </linearGradient>
                </defs>
                <path :d="item.path + ' L98,46 H2 Z'" :fill="'url(#' + fillId + item.key + ')'" />
                <path
                  :d="item.path"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2.1"
                  stroke-linejoin="round"
                  stroke-linecap="round"
                />
              </svg>
            </dd>
            <dd v-if="item.key === 'latest'" class="detail changes">
              <span
                >环比 <b>{{ signed(kpis.mom) }}</b></span
              >
              <span
                >同比 <b>{{ signed(kpis.yoy) }}</b></span
              >
            </dd>
            <dd v-else class="detail">{{ period }}</dd>
          </div>
          <div v-for="item in counts" :key="item.id" class="panel indicator" :class="item.id">
            <dt :title="'按' + item.label.slice(0, 2) + '名称去重'">
              <component :is="item.icon" :size="17" />{{ item.label }}
            </dt>
            <dd class="reading">
              <b :id="item.id">{{ fmt(item.value) }}</b>
              <small>{{ item.unit }}</small>
              <svg
                v-if="item.leaders.length > 1 && item.leaders[0].sales"
                class="mini"
                viewBox="0 0 100 46"
                role="img"
                :aria-label="'区间销量前 ' + item.leaders.length + ' 名对比'"
              >
                <rect
                  v-for="(row, i) in item.leaders"
                  :key="i"
                  :x="2 + i * 10"
                  :y="43 - (39 * row.sales) / item.leaders[0].sales"
                  width="6"
                  :height="(39 * row.sales) / item.leaders[0].sales"
                  rx="2.5"
                  fill="currentColor"
                  :opacity="1 - i * 0.062"
                >
                  <title>{{ row.name }} · {{ fmt(row.sales) }} 辆</title>
                </rect>
              </svg>
            </dd>
            <dd v-if="item.leaders.length > 1" class="detail leader">
              销量第一
              <b :title="item.leaders[0].name">{{ item.leaders[0].name }}</b>
              <span>{{ marketShare(item.leaders[0].share, item.leaders[0].sales) }}</span>
            </dd>
            <dd v-else class="detail">按{{ item.label.slice(0, 2) }}名称去重</dd>
          </div>
        </dl>
        <p
          v-if="scope.vehicle && (scope.vehicle_ambiguous || data.top_vehicles.length > 1)"
          class="notice"
        >
          此筛选按车系名称汇总销量，排行中按厂商、能源和编号分列。
        </p>
        <div class="plots">
          <section class="panel trend" aria-labelledby="trendHeading">
            <header class="section-head">
              <h2 id="trendHeading">市场趋势<small>月度销量</small></h2>
              <ViewToggle v-model:view="trendView" />
            </header>
            <LineChart v-if="trendView === 'chart'" id="monthlyChart" v-bind="trend" moving-average />
            <MonthlyTable v-else :monthly="monthly" />
            <div class="section-head caption">
              <div class="summary">
                <span>{{ scope.months }} 个观测月</span
                ><span
                  >月均 <b>{{ fmt(average, 0) }}</b> 辆</span
                >
                <span v-if="peak"
                  >峰值 <b>{{ fmt(peak.sales) }}</b> 辆 · {{ peak.month }}</span
                >
              </div>
              <div class="toolbar">
                <RouterLink :to="analysisLink('growth')"
                  >增长拆解 <ArrowUpRight :size="14"
                /></RouterLink>
                <RouterLink :to="analysisLink()">进入市场分析 <ArrowUpRight :size="14" /></RouterLink>
              </div>
            </div>
          </section>
          <EnergyMix :distribution="distribution" :expanded="false" note="区间累计销量（辆）">
            <RouterLink :to="analysisLink('energy')">结构明细 <ArrowUpRight :size="14" /></RouterLink>
          </EnergyMix>
        </div>
        <div class="leaders">
          <section class="panel stack vehicle-leaders" aria-labelledby="vehicleHeading">
            <header class="section-head">
              <h2 id="vehicleHeading">车型销量前十<small>按区间累计销量</small></h2>
              <RouterLink :to="analysisLink('vehicle')">完整排行 <ArrowUpRight :size="14" /></RouterLink>
            </header>
            <div class="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>排名</th>
                    <th>车型</th>
                    <th>厂商</th>
                    <th>能源类型</th>
                    <th class="num">销量（辆）</th>
                    <th class="num">{{ maker || vehicle ? '筛选内占比' : '份额' }}</th>
                  </tr>
                </thead>
                <tbody id="topVehicles">
                  <tr v-for="item in data.top_vehicles" :key="item.rank ?? item.name">
                    <td>
                      <span class="rank" :class="{ high: item.rank != null && item.rank <= 3 }">{{
                        item.rank
                      }}</span>
                    </td>
                    <td>
                      <RouterLink
                        :to="vehicleLink(item, appliedQuery(), session.energy)"
                        :title="'查看 ' + item.name + ' 的详情'"
                        >{{ item.name }}</RouterLink
                      >
                      <RouterLink
                        v-if="session.analyst && !item.ambiguous"
                        class="forecast-link"
                        :to="forecastLink(item.name)"
                        >预测 <ChevronRight :size="12"
                      /></RouterLink>
                      <small class="compact-meta">{{ item.maker }} · {{ item.energy_type }}</small>
                      <small v-if="item.ambiguous"
                        >同名车系 · 编号 {{ item.vehicle_id || '缺失' }}</small
                      >
                    </td>
                    <td>{{ item.maker }}</td>
                    <td>
                      <span class="tag">{{ item.energy_type }}</span>
                    </td>
                    <td class="num">{{ fmt(item.sales) }}</td>
                    <td class="num">{{ marketShare(item.share, item.sales) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>
          <section class="panel stack" aria-labelledby="makerHeading">
            <header class="section-head">
              <h2 id="makerHeading">厂商销量前十<small>按区间累计销量</small></h2>
              <RouterLink :to="analysisLink('maker')">完整排行 <ArrowUpRight :size="14" /></RouterLink>
            </header>
            <RankBars
              v-if="data.top_makers.length"
              :items="data.top_makers"
              selectable
              @select="filterMaker($event.name)"
            />
            <Feedback v-else :empty="true" />
          </section>
        </div>
        <div id="marketScope" class="meta-line">
          <span
            ><Database :size="14" /> 筛选命中 <b>{{ fmt(scope.rows) }}</b> 条销量记录</span
          >
          <span
            >全版能源识别覆盖率 <b>{{ pct(profile.all_energy_match_rate) }}</b></span
          >
          <span
            >数据截止 <b>{{ meta.cutoff }}</b></span
          >
          <span v-if="meta.updated_at"
            >更新时间 <b>{{ updatedAt }}</b></span
          >
          <span class="toolbar push">
            <button class="link" @click="showData">统计口径 <ChevronRight :size="14" /></button>
            <RouterLink to="/quality">数据质量与来源 <ArrowUpRight :size="13" /></RouterLink>
          </span>
        </div>
        <details id="marketData" class="panel stack">
          <summary>数据概况与统计口径 · {{ meta.version }}</summary>
          <dl class="scope-grid">
            <div>
              <dt>数据覆盖周期</dt>
              <dd>
                {{
                  profile.all_sales_rows
                    ? monthLabel(profile.all_sales_start) + ' — ' + monthLabel(profile.all_sales_end)
                    : '暂无数据'
                }}
              </dd>
            </div>
            <div>
              <dt>有效销量记录</dt>
              <dd>{{ fmt(profile.all_sales_rows) }} 条</dd>
            </div>
            <div>
              <dt>车辆配置</dt>
              <dd>{{ fmt(profile.spec_rows) }} 款</dd>
            </div>
            <div>
              <dt>新能源销量样本</dt>
              <dd>{{ fmt(profile.nev_rows) }} 条</dd>
            </div>
            <div>
              <dt>能源识别覆盖率</dt>
              <dd>
                {{
                  profile.all_energy_match_rate == null ? '未评估' : pct(profile.all_energy_match_rate)
                }}
              </dd>
              <dd class="muted">
                {{ fmt(profile.all_energy_matched_rows) }} / {{ fmt(profile.all_sales_rows) }} 条
              </dd>
            </div>
            <div>
              <dt>销量加权能源覆盖率</dt>
              <dd>
                {{
                  profile.all_energy_weighted_rate == null
                    ? '未评估'
                    : pct(profile.all_energy_weighted_rate)
                }}
              </dd>
              <dd class="muted">
                {{ fmt(profile.all_energy_matched_sales) }} / {{ fmt(profile.all_sales_volume) }} 辆
              </dd>
            </div>
          </dl>
          <p class="note">
            以上概况统计当前数据版本的全部记录，不随页面筛选变化。待核验
            {{ fmt(profile.pending_verify_rows) }} 条、未匹配
            {{ fmt(profile.energy_unmatched_rows) }} 条、未知类别
            {{ fmt(profile.energy_unknown_rows) }} 条。
          </p>
          <ul class="definitions note">
            <li v-for="(text, key) in meta.definitions" :key="key">{{ text }}</li>
          </ul>
        </details>
      </template>
    </template>
  </div>
</template>

<style scoped>
.overview {
  --gutter: clamp(12px, 1.25vw, 20px);
  gap: var(--gutter);
  container-type: inline-size;
}
.indicators,
.plots,
.leaders {
  display: grid;
  gap: var(--gutter);
  grid-template-columns: minmax(0, 1.6fr) minmax(375px, 1fr);
}
.indicators {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}
.indicator {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 8px;
  padding: 17px clamp(14px, 1.5vw, 24px);
  container-type: inline-size;
}
.indicator dt {
  margin: 0;
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--muted);
  font-size: 13px;
  font-weight: 530;
}
.indicator dt svg,
.mini {
  color: var(--accent);
}
.latest {
  --accent: white;
  color: white;
  background: #2959dc;
  border-color: #2959dc;
  box-shadow: 0 4px 12px #2959dc1c;
}
.total {
  --accent: #2959dc;
}
.kpiVehicles {
  --accent: #149e91;
}
.kpiMakers {
  --accent: #8b78dc;
}
.indicator .reading {
  display: flex;
  align-items: baseline;
  gap: 5px;
  min-width: 0;
}
.reading b {
  line-height: 1.18;
  font-size: clamp(20px, 12cqw, 36px);
  font-weight: 675;
  letter-spacing: -0.04em;
}
.reading small {
  font-size: 13px;
  font-weight: 500;
}
.mini {
  align-self: center;
  margin-left: auto;
  min-width: 0;
  width: 32%;
  flex-shrink: 1;
}
.indicator .detail {
  line-height: 1.55;
  color: var(--muted);
  font-size: 12px;
  font-weight: 430;
  display: flex;
  flex-wrap: wrap;
  gap: 4px 7px;
}
.latest dt,
.latest .changes,
.latest small {
  color: #eff4ff;
}
.latest .changes {
  gap: 2px 16px;
}
.changes b {
  margin-left: 3px;
  font-size: 13px;
  color: white;
  font-weight: 620;
}
.indicator .leader {
  flex-wrap: nowrap;
  white-space: nowrap;
  align-items: center;
}
.leader b {
  color: var(--ink);
  font-weight: 550;
  text-overflow: ellipsis;
  overflow: hidden;
}
.overview a {
  font-weight: 550;
  font-size: 13px;
}
.overview h2 {
  font-size: 17px;
}
.trend {
  display: flex;
  flex-direction: column;
}
.trend .caption {
  border-top: 1px solid var(--line-soft);
  padding-top: 12px;
  margin-top: auto;
}
.trend :deep(.table-wrap) {
  margin-block: 12px;
  max-height: 310px;
}
.summary {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 16px;
  color: var(--muted);
  font-size: 12px;
}
.summary b {
  color: var(--ink);
  font-weight: 600;
}
.vehicle-leaders {
  container-type: inline-size;
}
.vehicle-leaders .table-wrap {
  border: none;
  border-radius: 6px 6px 0 0;
  max-height: none;
}
.vehicle-leaders :is(th, td) {
  padding: 10px 8px;
}
.vehicle-leaders td:nth-child(2) {
  white-space: normal;
  overflow-wrap: anywhere;
}
.vehicle-leaders td:nth-child(2) a:first-child {
  font-weight: 610;
  color: var(--ink);
}
.vehicle-leaders td:nth-child(2) a:hover {
  color: var(--blue);
}
.vehicle-leaders td:nth-child(5) {
  font-weight: 600;
}
.compact-meta {
  display: none;
}
@container (max-width: 590px) {
  .vehicle-leaders tr > :is(:nth-child(3), :nth-child(4)) {
    display: none;
  }
  .compact-meta {
    display: block;
    font-size: 11px;
  }
}
@container (max-width: 370px) {
  .vehicle-leaders :is(th, td) {
    padding-inline: 4px;
    font-size: 12px;
  }
  .vehicle-leaders td:nth-child(2) {
    max-width: 118px;
  }
}
.rank {
  display: inline-grid;
  place-items: center;
  border-radius: 6px;
  width: 24px;
  height: 24px;
  color: var(--muted);
}
.rank.high {
  background: #ebf1ff;
  color: #244fc4;
  font-weight: 650;
}
tr:first-child .rank.high {
  background: var(--blue);
  color: white;
}
.overview .forecast-link {
  margin-left: 8px;
  font-size: 12px;
  white-space: nowrap;
}
.empty-state {
  text-align: center;
  padding: 40px 20px;
}
.scope-grid {
  display: grid;
  grid-template-columns: 1.7fr repeat(3, 1fr) 1.17fr 1.52fr;
  gap: 16px;
}
.scope-grid dt + dd {
  font-size: 17px;
  font-weight: 590;
}
#marketData {
  scroll-margin-top: 80px;
}
.definitions {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 4px 24px;
}
.definitions li {
  margin: 0;
  line-height: 1.7;
}
@container (max-width: 1150px) {
  .scope-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
@container (max-width: 930px) {
  .indicators {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .plots,
  .leaders {
    grid-template-columns: minmax(0, 1fr);
  }
}
@container (max-width: 650px) {
  .scope-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .scope-grid dt + dd {
    font-size: 15px;
  }
  .definitions {
    grid-template-columns: 1fr;
  }
  .indicator {
    padding: 14px;
  }
  #marketScope .push {
    margin-left: 0;
  }
}
@container (max-width: 230px) {
  .indicator dt {
    font-size: 12px;
    gap: 5px;
  }
  .indicator .changes {
    gap: 0 8px;
  }
  .changes b {
    font-size: 12px;
    margin: 0;
  }
}
@container (max-width: 195px) {
  .indicator .detail {
    font-size: 11px;
    gap: 0 6px;
  }
  .indicator .changes {
    flex-direction: column;
  }
  .indicator .reading {
    gap: 3px;
  }
  .reading b {
    font-size: clamp(16px, 14cqw, 25px);
  }
  .reading small {
    font-size: 11px;
  }
  .latest .mini,
  .total .mini {
    display: none;
  }
  .indicator dt svg {
    display: none;
  }
}
</style>
