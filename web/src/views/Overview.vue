<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowUpRight, ChevronRight } from '@lucide/vue'
import { vehicleLink } from '../api/vehicle'
import { useMarket } from '../composables/useMarket'
import MonthlyTable from '../components/MonthlyTable.vue'
import { monthLabel } from '../api/terms'
import { dateTime, fmt, marketShare, pct, signed } from '../api/view'
import { useSession } from '../stores/session'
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
  return monthLabel(s.start_month) + ' — ' + monthLabel(s.end_month)
})
const updatedAt = computed(() =>
  meta.value?.updated_at ? dateTime(meta.value.updated_at) : '暂无在线记录',
)

const average = computed(() => {
  const total = kpis.value?.total_sales
  const count = scope.value?.months
  return total != null && count ? total / count : null
})
const peak = computed(() => monthly.value.reduce((a, b) => (a.sales >= b.sales ? a : b)))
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
function trendClass(value: number | null) {
  return value != null && value > 0 ? 'up' : value != null && value < 0 ? 'down' : ''
}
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
    <Feedback :error="error" :loading="loading" :on-retry="refresh" label="正在汇总市场指标…" />
    <template v-if="data && kpis && scope && meta && profile">
      <section v-if="!scope.rows" class="panel empty-state" role="status">
        <h2>当前筛选条件下没有销量记录</h2>
        <p class="note">请调整时间、能源类型、厂商或车型，也可重置筛选条件。</p>
      </section>
      <template v-else>
        <section class="panel kpi-panel" aria-label="关键指标">
          <dl class="kpi-strip">
            <div>
              <dt>样本累计销量（辆）</dt>
              <dd class="primary" id="kpiTotal">{{ fmt(kpis.total_sales) }}</dd>
              <dd class="muted">{{ period }}</dd>
            </div>
            <div>
              <dt>
                {{ kpis.latest_month ? monthLabel(kpis.latest_month) + '销量（辆）' : '最新月份销量' }}
              </dt>
              <dd id="kpiLatest">{{ fmt(kpis.latest_sales) }}</dd>
              <dd class="muted changes">
                <span
                  >环比
                  <span class="delta" :class="trendClass(kpis.mom)">{{ signed(kpis.mom) }}</span></span
                >
                <span
                  >同比
                  <span class="delta" :class="trendClass(kpis.yoy)">{{ signed(kpis.yoy) }}</span></span
                >
              </dd>
            </div>
            <div>
              <dt>车系数量（个）</dt>
              <dd id="kpiVehicles">{{ fmt(kpis.vehicle_count) }}</dd>
              <dd class="muted">按车系名称去重</dd>
            </div>
            <div>
              <dt>厂商数量（家）</dt>
              <dd id="kpiMakers">{{ fmt(kpis.maker_count) }}</dd>
              <dd class="muted">按厂商名称去重</dd>
            </div>
          </dl>
          <div id="marketScope" class="meta-line">
            <span
              >筛选命中 <b>{{ fmt(scope.rows) }}</b> 条销量记录</span
            >
            <span
              >全版能源识别覆盖率 <b>{{ pct(profile.all_energy_match_rate) }}</b></span
            >
            <span
              >数据截止 <b>{{ meta.cutoff }}</b></span
            >
            <span
              >更新时间 <b>{{ updatedAt }}</b></span
            >
            <span class="toolbar push">
              <button class="link" @click="showData">统计口径 <ChevronRight :size="14" /></button>
              <RouterLink to="/quality">数据质量与来源 <ArrowUpRight :size="13" /></RouterLink>
            </span>
          </div>
          <p
            v-if="scope.vehicle && (scope.vehicle_ambiguous || data.top_vehicles.length > 1)"
            class="notice"
          >
            此筛选按车系名称汇总销量，排行中按厂商、能源和编号分列。
          </p>
        </section>
        <div class="plots">
          <section class="panel trend" aria-labelledby="trendHeading">
            <header class="section-head">
              <h2 id="trendHeading">市场趋势<small>月度销量（辆）</small></h2>
              <ViewToggle v-model:view="trendView" />
            </header>
            <LineChart v-if="trendView === 'chart'" id="monthlyChart" v-bind="trend" />
            <MonthlyTable v-else :monthly="monthly" />
            <div class="section-head caption">
              <small
                >{{ scope.months }} 个观测月 · 月均 {{ fmt(average, 0) }} 辆 · 峰值 {{ peak.month }}（{{
                  fmt(peak.sales)
                }}
                辆）</small
              >
              <RouterLink :to="analysisLink()">进入市场分析 <ArrowUpRight :size="14" /></RouterLink>
            </div>
          </section>
          <EnergyMix :distribution="distribution" :expanded="false" note="区间累计销量（辆）" />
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
.kpi-panel {
  display: grid;
  gap: 12px;
  padding-bottom: 12px;
}
.kpi-panel .meta-line {
  padding-top: 10px;
  border-top: 1px solid var(--line-soft);
}
.changes {
  display: flex;
  flex-wrap: wrap;
  gap: 0 10px;
}
.changes > span {
  white-space: nowrap;
}
#kpiTotal {
  color: var(--blue);
}
.overview a {
  font-weight: 550;
  font-size: 13px;
}
.vehicle-leaders {
  container-type: inline-size;
}
.vehicle-leaders .table-wrap {
  max-height: none;
}
.vehicle-leaders :is(th, td) {
  padding-inline: 8px;
}
.vehicle-leaders td:nth-child(2) {
  white-space: normal;
  overflow-wrap: anywhere;
}
.vehicle-leaders td:nth-child(2) a:first-child {
  font-weight: 600;
}
.vehicle-leaders td:nth-child(5) {
  font-weight: 600;
}
.compact-meta {
  display: none;
}
@container (max-width: 555px) {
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
.plots {
  display: grid;
  grid-template-columns: minmax(0, 1.5fr) minmax(340px, 1fr);
  gap: 18px;
}
.leaders {
  display: grid;
  grid-template-columns: minmax(0, 1.4fr) minmax(0, 1fr);
  gap: 18px;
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
.overview .forecast-link {
  margin-left: 8px;
  font-size: 12px;
  white-space: nowrap;
}
.up {
  color: var(--up);
}
.down {
  color: var(--down);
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
@media (max-width: 1350px) {
  .scope-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
@media (max-width: 1150px) {
  .kpi-panel .meta-line {
    gap: 4px 10px;
  }
  .plots,
  .leaders {
    grid-template-columns: minmax(0, 1fr);
  }
}
@media (max-width: 740px) {
  .scope-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .scope-grid dt + dd {
    font-size: 15px;
  }
  .definitions {
    grid-template-columns: 1fr;
  }
  .kpi-strip {
    gap: 12px 8px;
  }
  .kpi-strip dd.primary {
    font-size: clamp(19px, 5.7vw, 24px);
  }
  .kpi-strip .muted {
    font-size: 11px;
  }
  .kpi-panel .meta-line {
    gap: 2px 12px;
  }
  .kpi-panel .meta-line .push {
    margin-left: 0;
  }
  .trend h2 small {
    display: block;
    margin-left: 0;
  }
  .plots,
  .leaders {
    gap: 13px;
  }
}
</style>
