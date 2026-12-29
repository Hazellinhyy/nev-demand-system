<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter, type LocationQuery } from 'vue-router'
import { ArrowUpRight, ChevronRight, Download, Search } from '@lucide/vue'
import { download, query } from '../api'
import type { Comparison, Ranking } from '../api/market'
import { vehicleLink } from '../api/vehicle'
import { useMarket } from '../composables/useMarket'
import MonthlyTable from '../components/MonthlyTable.vue'
import { monthLabel } from '../api/terms'
import { fmt, marketShare, signed, useAction, useLoad } from '../api/view'
import { useSession } from '../stores/session'
import AdminPagination from '../components/AdminPagination.vue'
import EnergyMix from '../components/EnergyMix.vue'
import EnergyGrowth from '../components/EnergyGrowth.vue'
import Feedback from '../components/Feedback.vue'
import LineChart from '../components/LineChart.vue'
import MarketLayers from '../components/MarketLayers.vue'
import RankBars from '../components/RankBars.vue'
import ScopeBar from '../components/ScopeBar.vue'
import SortTh from '../components/SortTh.vue'
import ViewToggle from '../components/ViewToggle.vue'

defineOptions({ name: 'MarketAnalysis' })

type Tab = 'monthly' | 'vehicle' | 'maker' | 'brand' | 'growth' | 'energy'
const tabs: { value: Tab; label: string }[] = [
  { value: 'monthly', label: '月度走势' },
  { value: 'vehicle', label: '车型销量' },
  { value: 'maker', label: '厂商销量' },
  { value: 'brand', label: '品牌销量' },
  { value: 'growth', label: '增长拆解' },
  { value: 'energy', label: '能源结构' },
]
const session = useSession()
const route = useRoute()
const router = useRouter()
const tab = computed(() => tabs.find((t) => route.query.tab === t.value)?.value ?? 'monthly')
const ranked = computed(() => ['vehicle', 'maker', 'brand'].includes(tab.value))
const pageSizes = [10, 20, 50, 100]
const sortFields = ['name', 'sales', 'latest_sales', 'share', 'mom', 'yoy']
const view = ref<'chart' | 'table'>('chart')
const q = ref('')
const search = ref('')
const sort = ref('sales')
const order = ref<'asc' | 'desc'>('desc')
const page = ref(1)
const pageSize = ref(10)
function listQuery() {
  return {
    q: q.value || undefined,
    sort: sort.value === 'sales' ? undefined : sort.value,
    order: order.value === 'desc' ? undefined : order.value,
    page: page.value === 1 ? undefined : String(page.value),
    page_size: pageSize.value === 10 ? undefined : String(pageSize.value),
    view: view.value === 'chart' ? undefined : view.value,
  }
}
const {
  data,
  waiting,
  loading,
  error,
  refresh,
  filters,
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
} = useMarket(listQuery)
const comparison = computed<Comparison>(() => (route.query.comparison === 'mom' ? 'mom' : 'yoy'))
const growth = computed(() => data.value?.growth?.[comparison.value])
const matched = computed(() => route.query.sample === 'matched')
const canExport = computed(() => {
  if (ranked.value) return !!items.value.length && search.value.trim() === q.value
  if (tab.value !== 'growth') return true
  return matched.value ? !!growth.value?.matched?.count : !!growth.value?.items.length
})
function selectSample(value: boolean) {
  return router.replace({ query: { ...route.query, sample: value ? 'matched' : undefined } })
}
function compare(value: Comparison) {
  return router.replace({ query: { ...route.query, comparison: value } })
}
function includeBase(month: string) {
  return router.replace({ query: { ...route.query, range: 'custom', start: month } })
}
function selectTab(value: Tab) {
  if (value === tab.value) return
  return router.replace({
    path: '/analysis',
    query: { ...appliedQuery(), tab: value, view: view.value === 'table' ? 'table' : undefined },
  })
}
async function showPanel(value: Tab) {
  await selectTab(value)
  await nextTick()
  const panel = document.getElementById('analysis-panel')
  panel?.focus({ preventScroll: true })
  panel?.scrollIntoView({ block: 'nearest' })
}
function navigateTabs(event: KeyboardEvent, index: number) {
  if (event.altKey || event.ctrlKey || event.metaKey) return
  const count = tabs.length
  let next: number
  switch (event.key) {
    case 'ArrowRight':
      next = (index + 1) % count
      break
    case 'ArrowLeft':
      next = (index + count - 1) % count
      break
    case 'Home':
      next = 0
      break
    case 'End':
      next = count - 1
      break
    default:
      return
  }
  event.preventDefault()
  const target = tabs[next].value
  document.getElementById('analysis-tab-' + target)?.focus()
  selectTab(target)
}
const ranking = useLoad<Ranking>()
const { busy, problem, perform } = useAction()

const params = computed(() => ({
  ...filters.value,
  version_digest: data.value?.meta.version_digest,
  dim: tab.value,
  comparison: tab.value === 'growth' ? comparison.value : undefined,
  sample: tab.value === 'growth' && matched.value ? 'matched' : undefined,
  ...(ranked.value ? { q: q.value, sort: sort.value, order: order.value } : {}),
}))
function detailLink(item: Ranking['items'][number]) {
  return vehicleLink(item, appliedQuery(), session.energy, listQuery())
}
// 下钻时保留来源榜单，手动改动筛选后则开始新的路径。能源条件由会话单独维护。
const layers = ref<{ query: LocationQuery; energy: string; target: string }[]>([])
function scopeKey(energy = session.energy, manufacturer = maker.value) {
  return JSON.stringify([
    session.version,
    preset.value,
    start.value,
    end.value,
    energy,
    manufacturer,
    vehicle.value,
  ])
}
watch(
  () => scopeKey(),
  (key) => {
    if (layers.value.at(-1)?.target !== key) layers.value = []
  },
)
async function drillInto(dimension: 'energy' | 'maker', name: string) {
  const energy = dimension === 'energy' ? name : session.energy
  const manufacturer = dimension === 'maker' ? name : maker.value
  const target = scopeKey(energy, manufacturer)
  const next = dimension === 'energy' ? 'maker' : 'vehicle'
  if (target === scopeKey()) return showPanel(next)
  layers.value.push({ query: route.query, energy: session.energy, target })
  session.energy = energy
  // 等筛选变化引起的页码归一完成，再切换到下一维度，避免旧榜单参数覆盖新路由。
  await nextTick()
  await router.replace({
    path: '/analysis',
    query: { ...appliedQuery(), maker: manufacturer || undefined, tab: next, view: listQuery().view },
  })
}
async function backLayer() {
  const previous = layers.value.pop()
  if (!previous) return
  session.energy = previous.energy
  await nextTick()
  await router.replace({ path: '/analysis', query: previous.query })
}
function selectRank(item: Ranking['items'][number]) {
  if (tab.value === 'maker') void drillInto('maker', item.name)
  if (tab.value === 'vehicle') void router.push(detailLink(item))
}
function loadRanking() {
  if (!ranked.value || !data.value?.scope.rows) return ranking.reset()
  return ranking.load(
    '/api/market/ranking' +
      query({
        ...params.value,
        page: page.value,
        page_size: pageSize.value,
      }),
  )
}
function find() {
  const next = search.value.trim()
  if (q.value === next && page.value === 1) return loadRanking()
  q.value = next
  page.value = 1
}
function resetRanking() {
  search.value = q.value = ''
  sort.value = 'sales'
  order.value = 'desc'
  page.value = 1
  pageSize.value = 10
}
function sortBy(field: string, numeric: boolean) {
  if (sort.value === field) order.value = order.value === 'asc' ? 'desc' : 'asc'
  else {
    sort.value = field
    order.value = numeric ? 'desc' : 'asc'
  }
  page.value = 1
}
watch(
  [filters, pageSize],
  () => {
    // 深链接首次等到版本截止月时才可计算起月，仍需保留链接中的榜单页码。
    if (!data.value && !loading.value && !error.value) return
    page.value = 1
  },
  { flush: 'sync' },
)
// 同一分析页的历史记录共享组件实例。读取完整榜单条件，防止地址已改变而导出仍沿用旧查询。
watch(
  () => route.query,
  (params, previous) => {
    if (route.path !== '/analysis') return
    view.value = params.view === 'table' ? 'table' : 'chart'
    if (!ranked.value) return resetRanking()
    const keyword = typeof params.q === 'string' ? params.q.trim().slice(0, 120) : ''
    // 翻页或切换视图仅更新已提交查询，保留尚未应用的输入。
    if (q.value !== keyword || params.tab !== previous?.tab) search.value = keyword
    q.value = keyword
    const field = params.sort
    sort.value =
      typeof field === 'string' &&
      (sortFields.includes(field) || (field === 'vehicles' && tab.value !== 'vehicle'))
        ? field
        : 'sales'
    order.value = params.order === 'asc' ? 'asc' : 'desc'
    pageSize.value =
      typeof params.page_size === 'string' && pageSizes.includes(Number(params.page_size))
        ? Number(params.page_size)
        : 10
    page.value =
      typeof params.page === 'string' && /^[1-9]\d{0,5}$/.test(params.page) ? Number(params.page) : 1
  },
  { immediate: true },
)
watch(
  [params, page, pageSize],
  () => {
    problem.value = ''
    void loadRanking()
  },
  { immediate: true },
)
const items = computed(() => ranking.data.value?.items ?? [])
const makerGroups = computed(() => {
  const totals = new Map<string, number>()
  for (const row of items.value) {
    if (row.maker) totals.set(row.maker, (totals.get(row.maker) ?? 0) + row.sales)
  }
  return [...totals].sort((a, b) => b[1] - a[1])
})
const rangeText = computed(() =>
  scope.value?.start_month
    ? monthLabel(scope.value.start_month) +
      ' — ' +
      monthLabel(scope.value.end_month) +
      '（' +
      scope.value.months +
      ' 个月）'
    : '暂无记录',
)
const criterion = computed(() =>
  [
    '统计口径：' + rangeText.value,
    '能源类型：' + (scope.value?.energy_type || '全部能源类型'),
    '厂商：' + (scope.value?.maker || '全部厂商'),
    '车型：' + (scope.value?.vehicle || '全部车型'),
    '单位：辆',
    '数据版本：' +
      (data.value?.meta.version || '—') +
      '，数据截止 ' +
      monthLabel(data.value?.meta.cutoff),
  ].join(' · '),
)
const tabLabel = computed(() => tabs.find((item) => item.value === tab.value)?.label ?? '')
const definition = computed(() => data.value?.meta.definitions ?? {})
const shareLabel = computed(() => (maker.value || vehicle.value ? '筛选内占比' : '市场份额'))

function exportCsv() {
  return perform(async (signal) => {
    const controller = new AbortController()
    const stop = watch(params, () => controller.abort())
    const period =
      tab.value === 'growth' && growth.value
        ? growth.value.base_month + '_' + growth.value.month
        : [scope.value?.start_month, scope.value?.end_month].filter(Boolean).join('_')
    try {
      await download(
        '/api/market/export.csv' + query(params.value),
        '市场分析_' + tabLabel.value + '_' + (period || '全部') + '.csv',
        AbortSignal.any([signal, controller.signal]),
      )
    } catch (error) {
      if (!controller.signal.aborted) throw error
    } finally {
      stop()
    }
  })
}
</script>

<template>
  <div class="stack analysis">
    <ScopeBar
      v-if="!waiting"
      v-model:preset="preset"
      v-model:start="start"
      v-model:end="end"
      v-model:maker="maker"
      v-model:vehicle="vehicle"
      :months="months"
      :makers="makers"
      :has-search="
        !!search || !!q || sort !== 'sales' || order !== 'desc' || page !== 1 || pageSize !== 10
      "
      @reset="resetRanking"
    />
    <Feedback :error="error" :loading="loading" :on-retry="refresh" />
    <template v-if="data && scope">
      <section v-if="!scope.rows" class="panel empty-state" role="status">
        <h2>当前筛选条件下没有销量记录</h2>
        <p class="note">请调整时间范围、能源类型、厂商或车型后重试。</p>
      </section>
      <template v-else>
        <section class="panel">
          <MarketLayers
            :data="data"
            @trend="showPanel('monthly')"
            @energy="drillInto('energy', $event)"
            @maker="drillInto('maker', $event)"
            @vehicle="router.push(vehicleLink($event, appliedQuery(), session.energy))"
          />
          <header class="section-head">
            <div class="tabs" role="tablist" aria-label="分析维度">
              <button
                v-for="(item, index) in tabs"
                :key="item.value"
                :id="'analysis-tab-' + item.value"
                role="tab"
                :aria-label="item.label"
                type="button"
                :aria-selected="tab === item.value"
                :tabindex="tab === item.value ? 0 : -1"
                aria-controls="analysis-panel"
                @keydown="navigateTabs($event, index)"
                @click="selectTab(item.value)"
              >
                <span class="long-label">{{ item.label }}</span><span class="short-label">{{
                  item.label.slice(0, 2)
                }}</span>
              </button>
            </div>
            <div class="toolbar">
              <button type="button" class="link" v-if="layers.length" @click="backLayer">
                返回上层
              </button>
              <ViewToggle v-model:view="view" />
              <button id="exportCsvBtn" type="button" :disabled="busy || !canExport" @click="exportCsv">
                <Download :size="15" />{{ busy ? '导出中…' : '导出 CSV' }}
              </button>
            </div>
          </header>
          <p class="note caption">{{ criterion }}</p>
          <p
            class="notice"
            v-if="scope.vehicle && (scope.vehicle_ambiguous || data.top_vehicles.length > 1)"
          >
            此筛选按车系名称汇总销量，排行中按厂商、能源和编号分列。
          </p>
          <div v-if="vehicle && session.analyst && !scope.vehicle_ambiguous" class="toolbar caption">
            <RouterLink :to="{ path: '/forecast', query: { vehicle: scope.vehicle } }"
              >预测此车型 <ChevronRight :size="14"
            /></RouterLink>
            <RouterLink :to="{ path: '/compare', query: { vehicle: scope.vehicle } }"
              >比较模型 <ArrowUpRight :size="14"
            /></RouterLink>
            <small>预测使用所选能源范围内最近的连续历史销量。</small>
          </div>
        </section>

        <section
          class="panel stack"
          id="analysis-panel"
          role="tabpanel"
          :aria-labelledby="'analysis-tab-' + tab"
          tabindex="0"
        >
          <template v-if="tab === 'monthly'">
            <header class="section-head">
              <h2>月度销量<small>逐月销量及环比、同比</small></h2>
            </header>
            <LineChart v-if="view === 'chart'" id="monthlyChart" v-bind="trend" />
            <MonthlyTable v-else :monthly="monthly" />
            <p class="note">
              {{ definition.mom }}；{{
                definition.yoy
              }}。上月或去年同月没有记录时，对应变化率显示为“—”，不按 0 计算。
            </p>
          </template>

          <template v-else-if="tab === 'growth'">
            <EnergyGrowth
              v-if="growth"
              :result="growth"
              :matched="matched"
              :view="view"
              :can-extend="!!start && start > growth.base_month && months.includes(growth.base_month)"
              @compare="compare"
              @sample="selectSample"
              @extend="includeBase"
            />
            <p v-else class="notice">当前服务还没有增长拆解数据，请重启本机服务后再试。</p>
          </template>

          <template v-else-if="tab === 'energy'">
            <h2 v-if="view === 'table'">能源结构</h2>
            <EnergyMix
              v-if="view === 'chart'"
              :distribution="distribution"
              :expanded="true"
              note="区间累计销量（辆）"
              embedded
            />
            <div v-else class="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>能源类型</th>
                    <th class="num">销量（辆）</th>
                    <th class="num">{{ shareLabel }}</th>
                    <th class="num">车系数量</th>
                  </tr>
                </thead>
                <tbody id="energyTable">
                  <tr v-for="item in data.energy" :key="item.energy_type">
                    <td>
                      <button
                        type="button"
                        class="link"
                        :title="'查看' + item.energy_type + '厂商销量'"
                        @click="drillInto('energy', item.energy_type)"
                      >
                        {{ item.energy_type }}
                      </button>
                    </td>
                    <td class="num">{{ fmt(item.sales) }}</td>
                    <td class="num">{{ marketShare(item.share, item.sales) }}</td>
                    <td class="num">{{ fmt(item.vehicles) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p class="note">
              {{ definition.share }}。能源类型依据车辆配置识别，未识别的记录归入“未匹配”。
            </p>
          </template>

          <template v-else>
            <header class="section-head">
              <h2>
                {{ tabLabel + '排行' }}<small>区间累计销量 · 统一比较末月 {{ scope.end_month }}</small>
              </h2>
            </header>
            <p v-if="tab === 'brand'" class="note">
              品牌按核验目录与车系、厂商唯一匹配。“未识别”合计无法归属的销量，计入分母，不占品牌名次。
            </p>
            <p class="note" id="rankingBasis">
              {{ definition.rank }}。{{ shareLabel }}以本次筛选的
              {{ fmt(data.kpis.total_sales) }} 辆为分母。
              <template v-if="maker || vehicle"
                >车型详情页另以同一时间与能源范围内全部厂商为参照。</template
              >
            </p>
            <form class="toolbar" @submit.prevent="find">
              <input
                type="search"
                id="rankSearch"
                v-model="search"
                :aria-label="tab === 'brand' ? '搜索品牌' : '搜索车型或厂商'"
                :placeholder="
                  tab === 'vehicle' ? '搜索车型或厂商' : tab === 'brand' ? '搜索品牌' : '搜索厂商'
                "
                maxlength="120"
              />
              <button type="submit"><Search :size="15" />查询</button>
              <small v-if="search.trim() !== q" role="status">点击查询应用新关键词</small>
              <small v-else-if="ranking.data.value"
                >共 {{ fmt(ranking.data.value.total) }} 条 ·
                {{ view === 'table' ? '点击表头排序' : '条长表示本页相对销量' }} ·
                导出全部匹配记录</small
              >
            </form>
            <Feedback
              :error="ranking.error.value"
              :loading="ranking.loading.value"
              :empty="!items.length"
              empty-text="没有匹配的排行记录，请修改关键词或重置筛选。"
              :on-retry="refresh"
            />
            <RankBars
              v-if="view === 'chart' && items.length"
              :items="items"
              :selectable="tab !== 'brand'"
              :detail="tab === 'vehicle'"
              @select="selectRank"
            />
            <div v-else-if="items.length" class="table-wrap">
              <table>
                <thead>
                  <tr>
                    <SortTh
                      field="name"
                      :numeric="false"
                      label="名称"
                      :sort="sort"
                      :order="order"
                      @select="sortBy"
                    />
                    <template v-if="tab === 'vehicle'">
                      <th>厂商</th>
                      <th>能源类型</th>
                      <th>售价（万元）</th>
                    </template>
                    <SortTh
                      v-else
                      field="vehicles"
                      :numeric="true"
                      label="车系数量"
                      :sort="sort"
                      :order="order"
                      @select="sortBy"
                    />
                    <SortTh
                      field="sales"
                      :numeric="true"
                      label="区间销量（辆）"
                      :sort="sort"
                      :order="order"
                      @select="sortBy"
                    />
                    <SortTh
                      field="share"
                      :numeric="true"
                      :label="shareLabel"
                      :sort="sort"
                      :order="order"
                      @select="sortBy"
                    />
                    <th>有销量月份</th>
                    <th>最近观测月</th>
                    <SortTh
                      field="latest_sales"
                      :numeric="true"
                      label="末月销量（辆）"
                      :sort="sort"
                      :order="order"
                      @select="sortBy"
                    />
                    <SortTh
                      field="mom"
                      :numeric="true"
                      label="末月环比"
                      :sort="sort"
                      :order="order"
                      @select="sortBy"
                    />
                    <SortTh
                      field="yoy"
                      :numeric="true"
                      label="末月同比"
                      :sort="sort"
                      :order="order"
                      @select="sortBy"
                    />
                    <th v-if="tab === 'maker' || (tab === 'vehicle' && session.analyst)">操作</th>
                  </tr>
                </thead>
                <tbody id="topTable">
                  <tr v-for="item in items" :key="item.rank ?? item.name">
                    <td>
                      <span class="rank" :class="{ high: item.rank != null && item.rank <= 3 }">{{
                        item.rank ?? '—'
                      }}</span>
                      <b class="name"
                        ><RouterLink v-if="tab === 'vehicle'" :to="detailLink(item)">{{
                          item.name
                        }}</RouterLink
                        ><template v-else>{{ item.name }}</template></b
                      >
                      <small v-if="item.ambiguous" class="warn wraptext"
                        >同名车系 · 编号 {{ item.vehicle_id || '缺失' }}</small
                      >
                    </td>
                    <template v-if="tab === 'vehicle'">
                      <td>{{ item.maker }}</td>
                      <td>
                        <span class="tag">{{ item.energy_type }}</span>
                      </td>
                      <td>{{ item.price_range || '暂无报价' }}</td>
                    </template>
                    <td v-else class="num">{{ fmt(item.vehicles) }}</td>
                    <td class="num">{{ fmt(item.sales) }}</td>
                    <td class="num">{{ marketShare(item.share, item.sales) }}</td>
                    <td class="num">{{ item.months }}</td>
                    <td>
                      {{ item.last_observation }}
                      <small v-if="item.latest_sales == null" class="muted"
                        >当月 {{ fmt(item.last_observed_sales) }} 辆</small
                      >
                    </td>
                    <td class="num">{{ fmt(item.latest_sales) }}</td>
                    <td class="num">{{ signed(item.mom) }}</td>
                    <td class="num">{{ signed(item.yoy) }}</td>
                    <td
                      v-if="tab === 'maker' || (tab === 'vehicle' && session.analyst)"
                      class="wrap actions"
                    >
                      <button v-if="tab === 'maker'" class="link" @click="drillInto('maker', item.name)">
                        按此厂商筛选
                      </button>
                      <template v-else-if="session.analyst">
                        <span v-if="item.ambiguous" class="muted">身份待核验，暂不可预测</span>
                        <RouterLink v-else :to="{ path: '/forecast', query: { vehicle: item.name } }"
                          >预测 <ChevronRight :size="13"
                        /></RouterLink>
                        <RouterLink
                          v-if="!item.ambiguous"
                          class="push"
                          :to="{ path: '/compare', query: { vehicle: item.name } }"
                          >模型比较 <ArrowUpRight :size="13"
                        /></RouterLink>
                      </template>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <details v-if="tab === 'vehicle' && makerGroups.length">
              <summary>按厂商汇总本页 {{ items.length }} 条车型记录</summary>
              <p class="note">仅合计当前页显示的车系。查看整个筛选范围请切换至厂商销量。</p>
              <div class="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>厂商</th>
                      <th class="num">本页销量（辆）</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="[name, sales] in makerGroups" :key="name">
                      <td>{{ name }}</td>
                      <td class="num">{{ fmt(sales) }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </details>
            <AdminPagination
              :sizes="pageSizes"
              v-if="items.length"
              v-model:page-size="pageSize"
              :page="ranking.data.value?.page ?? 1"
              :total="ranking.data.value?.total ?? 0"
              :disabled="ranking.loading.value"
              @go="page = $event"
            />
            <p class="note">
              {{ definition.rank_month }}。{{ definition.mom }}。{{ definition.yoy }}。{{
                definition.vehicle_count
              }}。
            </p>
          </template>
          <p v-if="problem" class="error toolbar">
            {{ problem }} <button type="button" @click="refresh">重新加载分析</button>
          </p>
        </section>
      </template>
    </template>
  </div>
</template>

<style scoped>
.short-label {
  display: none;
}
@media (max-width: 500px) {
  .analysis .tabs button {
    min-width: 0;
  }
  .long-label {
    display: none;
  }
  .short-label {
    display: inline;
  }
  .analysis .table-wrap :is(th, td) {
    padding-inline: 7px;
    font-size: 12px;
  }
  .analysis #topTable td:first-child {
    min-width: 104px;
  }
}

.empty-state {
  text-align: center;
  padding: 40px 20px;
}
.rank {
  display: inline-grid;
  place-items: center;
  border-radius: 6px;
  width: 25px;
  height: 25px;
  margin-right: 6px;
  color: #607088;
}
.rank.high {
  background: #dcf4ee;
  color: #086b62;
  font-weight: 650;
}
.name {
  font-weight: 600;
}
.actions a + a {
  margin-left: 12px;
}
#topTable td:first-child {
  white-space: normal;
  min-width: 150px;
}
#topTable td:first-child small {
  display: block;
}
@media (max-width: 740px) {
  .tabs {
    flex-wrap: wrap;
  }
  .tabs button {
    min-width: 76px;
  }
  .panel > .section-head .toolbar {
    width: 100%;
  }
}
</style>
