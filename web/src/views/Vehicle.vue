<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ArrowLeft, ArrowUpRight, ChartNoAxesCombined } from '@lucide/vue'
import { api, query } from '../api'
import { fmt, signed, marketShare, useLoad } from '../api/view'
import { calendarMonths, type VehicleDetail } from '../api/vehicle'
import { presetStart } from '../api/market'
import { predictionSeries, type Prediction } from '../api/prediction'
import { horizons, type VehicleHistory } from '../composables/useForecastVehicle'
import { useSession } from '../stores/session'
import Feedback from '../components/Feedback.vue'
import LineChart from '../components/LineChart.vue'
import ViewToggle from '../components/ViewToggle.vue'
import AdminPagination from '../components/AdminPagination.vue'

defineOptions({ name: 'VehicleView' })
const route = useRoute()
const session = useSession()
const field = (key: string) =>
  typeof route.query[key] === 'string' ? (route.query[key] as string) : undefined
const energy = computed(() => field('energy') || session.energy)
const vehicle = computed(() => field('vehicle') || '')
const mode = ref<'chart' | 'table'>('chart')
const period = ref('selection')
const horizon = ref(6)
const page = ref(1)
const size = ref(12)
const metric = ref<'sales' | 'share' | 'rank'>('sales')
const { data, loading, error, load, reset } = useLoad<VehicleDetail>()
const forecast = useLoad<Prediction>()
const history = useLoad<VehicleHistory>()
watch(data, (item) => {
  if (!item || item.ambiguous || !session.analyst) return history.reset()
  void history.load(
    '/api/forecast/history' + query({ vehicle: item.vehicle, energy_type: energy.value }),
  )
})
const restriction = computed(() => {
  const h = history.data.value
  if (!h) return ''
  if (h.version_digest !== data.value?.meta.version_digest)
    return '销量版本已变化，请重新加载详情后再预测。'
  if (h.stale)
    return '最后观测为 ' + h.last_observation + '，早于版本截止月，仅可进行符合条件的历史回测。'
  return h.history_months < 8
    ? '最近仅有 ' + h.history_months + ' 个月连续销量，单车预测至少需要 8 个月。'
    : ''
})
const selectedRange = computed(() => !!(field('start') || field('end') || field('range')))
const relative = computed(() => {
  const span = period.value === 'selection' ? !field('end') && field('range') : period.value
  return span === '12' || span === '36' ? span : ''
})
const waiting = computed(() => !!relative.value && !session.versions)
const args = computed(() => {
  const custom = period.value === 'selection'
  const start =
    relative.value && session.cutoff
      ? presetStart(relative.value, [session.cutoff])
      : custom
        ? field('start')
        : undefined
  return {
    vehicle: vehicle.value,
    maker: field('maker'),
    variant: field('variant'),
    vehicle_id: field('vehicle_id'),
    energy_type: energy.value,
    start,
    end: custom ? field('end') : undefined,
  }
})
function refresh() {
  page.value = 1
  forecast.reset()
  if (waiting.value || !vehicle.value || route.path !== '/vehicle') return reset()
  const { vehicle_id, ...params } = args.value
  const suffix = vehicle_id == null ? '' : '&vehicle_id=' + encodeURIComponent(vehicle_id)
  return load('/api/market/vehicle' + query(params) + suffix)
}
watch([args, waiting], refresh, { immediate: true })
watch(size, () => (page.value = 1))
watch(horizon, forecast.reset)
const kpis = computed(() => data.value?.kpis)
const ordered = computed(() =>
  [...(data.value?.monthly || [])]
    .reverse()
    .slice((page.value - 1) * size.value, page.value * size.value),
)
const trend = computed(() => {
  const rows = data.value?.monthly || []
  const labels = calendarMonths(rows)
  const points = new Map(rows.map((row) => [row.month, row[metric.value]]))
  const [name, unit] = { sales: ['实际销量', '辆'], share: ['市场份额', '%'], rank: ['市场排名', '名'] }[
    metric.value
  ]
  return { labels, unit, series: [{ name, values: labels.map((l) => points.get(l) ?? null) }] }
})
const forecastParams = computed(() => ({
  vehicle: data.value?.vehicle || vehicle.value,
  horizon: horizon.value,
  energy_type: energy.value,
}))
function switchEnergy() {
  session.energy = energy.value
}
async function predict() {
  const digest = data.value?.meta.version_digest
  if (!digest || forecast.loading.value) return
  await forecast.load(async (signal) => {
    const result = await api<Prediction>(
      '/api/forecast' + query({ ...forecastParams.value, algorithm: 'auto' }),
      { signal },
    )
    if (result.version_digest !== digest) throw new Error('销量版本已变更，请刷新详情后重新预测。')
    return result
  })
}
const projection = computed(() => forecast.data.value && predictionSeries(forecast.data.value))
const back = computed(() => ({
  path: '/analysis',
  query: {
    tab: 'vehicle',
    start: field('start'),
    end: field('end'),
    range: field('range'),
    maker: field('scope_maker'),
    vehicle: field('scope_vehicle'),
    q: field('q'),
    sort: field('sort'),
    order: field('order'),
    page: field('page'),
    page_size: field('page_size'),
    view: field('view'),
  },
}))
</script>

<template>
  <div class="stack vehicle-page">
    <div class="section-head">
      <RouterLink :to="back" @click="switchEnergy"><ArrowLeft :size="15" />车型排行</RouterLink>
      <div class="segmented">
        <button
          v-if="selectedRange"
          :aria-pressed="period === 'selection'"
          @click="period = 'selection'"
        >
          所选区间
        </button>
        <button
          v-for="choice in ['all', '12', '36']"
          :key="choice"
          :aria-pressed="
            period === choice || (!selectedRange && period === 'selection' && choice === 'all')
          "
          @click="period = choice"
        >
          {{ choice === 'all' ? '全部历史' : '近 ' + choice + ' 个月' }}
        </button>
      </div>
    </div>
    <Feedback
      :loading="loading || (waiting && !session.configError)"
      :error="error"
      :empty="!vehicle"
      empty-text="请从市场排行选择具体车型。"
      :on-retry="refresh"
    />
    <template v-if="data && kpis">
      <section class="panel stack" id="vehicleProfile">
        <header class="section-head">
          <div>
            <div class="toolbar">
              <h2 class="vehicle-name">{{ data.vehicle }}</h2>
              <span class="tag">{{ data.energy_type }}</span>
            </div>
            <p class="note">
              {{ data.maker }} · 品牌 {{ data.brand }} · {{ data.meta.version }} · 截至
              {{ data.meta.cutoff }}
            </p>
          </div>
          <div>
            <strong class="price">{{
              data.price_range ? data.price_range + ' 万元' : '暂无有效报价'
            }}</strong>
            <small v-if="data.price_month">{{ data.price_month }} 最近有效售价区间</small>
          </div>
        </header>
        <dl class="kpi-strip">
          <div>
            <dt>区间销量（辆）</dt>
            <dd class="primary">{{ fmt(kpis.total_sales) }}</dd>
            <small>{{ data.scope.start_month }} 至 {{ data.scope.end_month }}</small>
          </div>
          <div>
            <dt>{{ kpis.latest_month }} 销量（辆）</dt>
            <dd>{{ fmt(kpis.latest_sales) }}</dd>
            <small>环比 {{ signed(kpis.mom) }} · 同比 {{ signed(kpis.yoy) }}</small>
          </div>
          <div>
            <dt>市场份额</dt>
            <dd>{{ marketShare(kpis.share, kpis.total_sales) }}</dd>
            <small>{{ energy }} · 全部厂商共 {{ fmt(kpis.market_sales) }} 辆</small>
          </div>
          <div>
            <dt>区间销量排名</dt>
            <dd>
              {{ fmt(kpis.rank) }} <small>/ {{ fmt(kpis.market_vehicles) }}</small>
            </dd>
            <small>参照期 {{ data.market_start }} 至 {{ data.market_end }}</small>
          </div>
        </dl>
        <details>
          <summary>统计口径与品牌依据</summary>
          <p class="note">
            {{ data.brand_source }}。{{ data.meta.definitions.source }}
            价格为样本记录区间，不代表实时成交价。市场份额与排名按全部厂商在参照期内的同能源范围计算，
            包括本车型无记录的月份。车型自身的环比与同比只比较有实绩的对应月份，缺月不补零。
          </p>
        </details>
      </section>
      <section class="panel stack">
        <header class="section-head">
          <h2>
            历史表现<small>{{ data.scope.months }} 个观测月</small>
          </h2>
          <div class="toolbar">
            <select v-if="mode === 'chart'" v-model="metric" aria-label="趋势指标">
              <option value="sales">月度销量</option>
              <option value="share">市场份额</option>
              <option value="rank">市场排名</option>
            </select>
            <ViewToggle v-model:view="mode" />
          </div>
        </header>
        <LineChart v-if="mode === 'chart'" id="vehicleTrend" v-bind="trend" />
        <template v-else>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>月份</th>
                  <th>销量（辆）</th>
                  <th>环比</th>
                  <th>同比</th>
                  <th>份额</th>
                  <th>月排名</th>
                  <th>售价（万元）</th>
                </tr>
              </thead>
              <tbody id="vehicleMonths">
                <tr v-for="r in ordered" :key="r.month">
                  <td>{{ r.month }}</td>
                  <td>{{ fmt(r.sales) }}</td>
                  <td>{{ signed(r.mom) }}</td>
                  <td>{{ signed(r.yoy) }}</td>
                  <td>{{ marketShare(r.share, r.sales) }}</td>
                  <td>{{ fmt(r.rank) }}</td>
                  <td>{{ r.price_range || '—' }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <AdminPagination
            :sizes="[12, 24, 60]"
            v-model:page-size="size"
            :page="page"
            :total="data.monthly.length"
            :disabled="loading"
            @go="page = $event"
          />
        </template>
      </section>
      <section class="panel stack">
        <header class="section-head">
          <h2>未来销量预测<small>按完整连续历史训练</small></h2>
        </header>
        <p class="notice" v-if="data.ambiguous">
          存在同名车系。当前详情按厂商及编号核对，身份未明确前暂停单车预测。
        </p>
        <p class="note" v-else-if="!session.analyst">
          分析员或管理员可在此选择周期并运行预测。
          <button v-if="!session.user" class="link" @click="session.authOpen = true">登录</button>
        </p>
        <template v-else>
          <Feedback :error="history.error.value" :loading="history.loading.value" :on-retry="refresh" />
          <p class="notice" v-if="restriction">{{ restriction }}</p>
          <button
            v-if="history.data.value && history.data.value.version_digest !== data.meta.version_digest"
            type="button"
            @click="refresh"
          >
            重新加载详情
          </button>
          <div class="toolbar">
            <select :disabled="forecast.loading.value" v-model.number="horizon" aria-label="预测周期">
              <option v-for="n in horizons" :value="n" :key="n">{{ n }} 个月</option>
            </select>
            <button
              id="vehiclePredict"
              class="primary"
              :disabled="forecast.loading.value || !history.data.value || !!restriction"
              @click="predict"
            >
              <ChartNoAxesCombined :size="16" />自动预测
            </button>
            <RouterLink
              v-for="link in [
                ['/forecast', '选择模型'],
                ['/compare', '评估与比较'],
              ]"
              :key="link[0]"
              :to="{ path: link[0], query: { vehicle: data.vehicle, horizon } }"
              @click="switchEnergy"
              >{{ link[1] }}<ArrowUpRight :size="14"
            /></RouterLink>
          </div>
          <p
            v-if="history.data.value && history.data.value.version_digest === data.meta.version_digest"
            class="note"
          >
            按{{ energy }}范围内该车系最近一段连续销量训练（{{ history.data.value.history_labels[0] }} 至
            {{ history.data.value.last_observation }}）。
            <template v-if="field('variant') && field('variant') !== energy"
              >上方历史只列{{
                field('variant')
              }}记录，模型按所选能源范围取样，可能包含该车系其他能源类别的月份。</template
            >
            时间筛选仅影响上方展示。
          </p>
          <Feedback
            :loading="forecast.loading.value"
            :error="forecast.error.value"
            :on-retry="refresh"
          />
          <template v-if="forecast.data.value && projection">
            <LineChart id="vehicleForecast" v-bind="projection" />
            <p class="note">
              {{ forecast.data.value.model }} · 虚线为未来估计值。{{ forecast.data.value.note }}
            </p>
            <div class="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>未来月份</th>
                    <th>预测销量（辆）</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(label, i) in forecast.data.value.forecast_labels" :key="label">
                    <td>{{ label }}</td>
                    <td>{{ fmt(forecast.data.value.forecast_values[i]) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </template>
        </template>
      </section>
    </template>
  </div>
</template>
<style scoped>
.vehicle-name {
  font-size: 24px;
}
.price {
  display: block;
  color: var(--blue);
  font-size: 20px;
}
.vehicle-page a {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.vehicle-page .segmented {
  flex-wrap: wrap;
}
.vehicle-page .segmented button {
  padding-inline: 9px;
}
@media (max-width: 740px) {
  .kpi-strip {
    gap: 14px 10px;
  }
  .kpi-strip dd.primary {
    font-size: 21px;
  }
  .vehicle-page small {
    font-size: 11px;
  }
}
</style>
