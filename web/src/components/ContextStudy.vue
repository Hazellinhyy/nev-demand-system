<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ArrowDownToLine, ChartNoAxesCombined, FlaskConical } from '@lucide/vue'
import { api, query } from '../api'
import type { FactorStudy } from '../api/factors'
import FactorResults from './FactorResults.vue'
import { sourceLink, type ChargingMonth } from '../api/freshness'
import { fmt, pct, useLoad } from '../api/view'
import { horizons, type VehicleHistory } from '../composables/useForecastVehicle'
import { useSession } from '../stores/session'
import Feedback from './Feedback.vue'
import Modal from './Modal.vue'
import LineChart from './LineChart.vue'

interface Method {
  key: string
  name: string
  mae: number
  rmse: number
  wape: number | null
  smape: number | null
  forecast: number[]
}
interface Study {
  available: boolean
  reason: string
  vehicle: string
  history_months: number
  version_digest: string
  horizon: number
  folds: number
  points: number
  methods: Method[]
  windows: {
    train_end: string
    months: string[]
    actual: number[]
    predictions: Record<string, number[]>
    price_used: boolean
  }[]
  charging_at_origin: Record<string, ChargingMonth | null>
  factors: FactorStudy
  price_count: number
  price_reason: string | null
  price_folds: number
  price_break: string
  inputs: { other_sales: number[]; competitors: number[]; prices: (number | null)[] }
  as_of: string
  forecast_labels: string[]
  protocol: string
  limitation: string
}
const props = defineProps<{ history: VehicleHistory; horizon: number }>()
const session = useSession()
const emit = defineEmits<{ close: [] }>()
const duration = ref(props.horizon)
const selected = ref('market')
const { data, error, loading, load } = useLoad<Study>()
function run() {
  const digest = props.history.version_digest
  const params = {
    vehicle: props.history.vehicle,
    version_digest: digest,
    energy_type: session.energy,
    horizon: duration.value,
  }
  selected.value = 'market'
  return load(async (signal) => {
    const result = await api<Study>('/api/forecast/context' + query(params), { signal })
    if (
      result.version_digest !== digest ||
      result.vehicle !== params.vehicle ||
      result.horizon !== params.horizon
    )
      throw new Error('筛选条件或数据已变化，请关闭后重新检验。')
    return result
  })
}
watch(duration, run, { immediate: true })
const chosen = computed(() => data.value?.methods.find((m) => m.key === selected.value))
const peak = computed(() => Math.max(1, ...(data.value?.methods.map((m) => m.mae) ?? [])))
const summary = computed(() => {
  const methods = data.value?.methods
  if (!methods?.length) return ''
  const market = methods.find((m) => m.key === 'market')
  const sales = methods.find((m) => m.key === 'sales')
  const average = methods.find((m) => m.key === 'average')
  const seasonal = methods.find((m) => m.key === 'seasonal')
  if (!market || !sales || !average || !seasonal) return ''
  const change = (base: Method) => {
    const gap = market.mae - base.mae
    return gap === 0 ? '持平' : (gap > 0 ? '高 ' : '低 ') + fmt(Math.abs(gap), 1) + ' 辆'
  }
  return (
    '加入日历和市场信号后，月均绝对误差比只用本车销量的回归' +
    change(sales) +
    '，比近三月均值' +
    change(average) +
    '，比去年同期法' +
    change(seasonal) +
    '。'
  )
})
const chart = computed(() => {
  const method = chosen.value
  const windows = data.value?.windows
  if (!method || !windows) return
  return {
    labels: windows.flatMap((w) => w.months),
    series: [
      { name: '实际销量', values: windows.flatMap((w) => w.actual) },
      { name: method.name, values: windows.flatMap((w) => w.predictions[method.key]), dash: true },
    ],
  }
})
function exportStudy() {
  if (!data.value) return
  const file = new Blob([JSON.stringify(data.value, null, 2)], { type: 'application/json' })
  const link = document.createElement('a')
  const url = URL.createObjectURL(file)
  link.href = url
  link.download =
    data.value.vehicle + '_' + data.value.as_of + '_' + duration.value + '个月多因素检验.json'
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 30000)
}
</script>

<template>
  <Modal title="多因素检验" class="context-study" @close="emit('close')">
    <div class="stack" id="contextStudy">
      <header class="section-head">
        <div>
          <b>{{ history.vehicle }} · {{ session.energy }}</b>
          <div class="note">{{ history.history_months }} 个月连续销量，数据截至 {{ history.as_of }}</div>
        </div>
        <div class="segmented" role="group" aria-label="检验周期">
          <button
            v-for="h in horizons"
            :key="h"
            type="button"
            :aria-pressed="duration === h"
            @click="duration = h"
          >
            {{ h }} 个月
          </button>
        </div>
      </header>
      <Feedback :loading="loading" :error="error" :on-retry="run" label="正在按历史月份逐期检验…" />
      <div v-if="data && !data.available" role="status" class="notice">
        {{ data.reason }}可以试试更短的预测周期或历史较长的车型。
      </div>
      <template v-if="data?.available && chosen && chart">
        <div class="insight">
          <div class="section-head">
            <h3><FlaskConical :size="17" /> {{ data.folds }} 次滚动回测 · {{ data.points }} 个检验月</h3>
            <button class="link" @click="exportStudy"><ArrowDownToLine :size="15" />导出试验数据</button>
          </div>
          <p>{{ summary }}</p>
          <small>比较的是月销量。每次只用起点及以前的观测，不使用未来报价或其他车系的未来销量。</small>
        </div>
        <FactorResults :key="data.horizon" :study="data.factors" :folds="data.folds" />
        <div>
          <h3>同一批月份，哪种方法误差更小？</h3>
          <p class="note">各列越低越好。点击方法查看当时的预测和实绩。所有回归使用同一套固定参数。</p>
          <div class="table-wrap">
            <table id="contextScores">
              <thead>
                <tr>
                  <th>方法</th>
                  <th class="num">MAE（辆）</th>
                  <th class="num">RMSE（辆）</th>
                  <th class="num">WAPE</th>
                  <th class="num">sMAPE</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="m in data.methods" :key="m.key" :class="{ active: m.key === selected }">
                  <th scope="row">
                    <button :aria-pressed="m.key === selected" @click="selected = m.key">
                      {{ m.name }}
                    </button>
                  </th>
                  <td class="num">
                    <span class="track"><i :style="{ width: (100 * m.mae) / peak + '%' }"></i></span
                    >{{ fmt(m.mae, 1) }}
                  </td>
                  <td class="num">{{ fmt(m.rmse, 1) }}</td>
                  <td class="num">{{ pct(m.wape) }}</td>
                  <td class="num">{{ pct(m.smape) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
        <div class="market-inputs">
          <div>
            <strong>{{ fmt(data.inputs.other_sales.at(-1)) }} 辆</strong
            ><span>同范围其他车系末月销量</span>
          </div>
          <div>
            <strong>{{ fmt(data.inputs.competitors.at(-1)) }} 个</strong><span>末月其他在榜车系</span>
          </div>
          <div>
            <strong>{{ data.price_count }} / {{ data.history_months }} 个月</strong
            ><span>有效报价覆盖</span>
          </div>
        </div>
        <p id="priceEvidence" class="note">
          本表的车系报价取区间中点。上方外部因素使用汽车制造业出厂价格环比，两者都无法代表本车成交价。{{
            data.price_reason ||
            (data.price_folds
              ? '共 ' + data.price_folds + ' 次回测使用报价，其他窗口沿用市场模型。'
              : '仅末次外推可使用报价。所有检验窗口都沿用市场模型，尚无法评价报价的贡献。')
          }}
        </p>
        <section>
          <h3><ChartNoAxesCombined :size="17" /> {{ chosen.name }} · 历史检验</h3>
          <LineChart id="contextChart" v-bind="chart" />
          <details>
            <summary>逐月核对训练截止月、预测与实绩</summary>
            <div class="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>训练截至</th>
                    <th>检验月份</th>
                    <th class="num">实绩（辆）</th>
                    <th class="num">预测（辆）</th>
                    <th class="num">预测减实绩</th>
                  </tr>
                </thead>
                <tbody>
                  <template v-for="w in data.windows" :key="w.train_end">
                    <tr v-for="(m, i) in w.months" :key="m">
                      <td>{{ w.train_end }}</td>
                      <td>{{ m }}</td>
                      <td class="num">{{ fmt(w.actual[i]) }}</td>
                      <td class="num">{{ fmt(w.predictions[selected][i], 1) }}</td>
                      <td class="num">{{ fmt(w.predictions[selected][i] - w.actual[i], 1) }}</td>
                    </tr>
                  </template>
                </tbody>
              </table>
            </div>
          </details>
        </section>
        <section>
          <h3>{{ chosen.name }} · 样本外推（辆）</h3>
          <p class="note">
            以 {{ data.as_of }} 为起点，以下月份不参与上方评分。切换方法只用于比较，不会改写正式报告。
          </p>
          <dl class="facts">
            <div v-for="(m, i) in data.forecast_labels" :key="m">
              <dt>{{ m }}</dt>
              <dd>{{ fmt(chosen.forecast[i]) }}</dd>
            </div>
          </dl>
        </section>
        <details id="originReports">
          <summary>每个预测起点能看到哪一期充电月报？</summary>
          <p class="note">
            下表为起点月末前已公布的全国充电枪总量。上方外部因素检验只使用其中公共充电枪存量的环比变化，须能核实连续两个月的原文。
          </p>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>起点</th>
                  <th>最新统计月</th>
                  <th>原文发布日期</th>
                  <th class="num">全国（万枪）</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(article, origin) in data.charging_at_origin" :key="origin">
                  <td>{{ origin }}</td>
                  <template v-if="article">
                    <td>{{ article.month }}</td>
                    <td>
                      <a :href="sourceLink(article.url)" rel="noopener noreferrer" target="_blank">{{
                        article.published
                      }}</a>
                    </td>
                    <td class="num">{{ fmt(article.total) }}</td>
                  </template>
                  <td v-else colspan="3">当时没有已收录的月报</td>
                </tr>
              </tbody>
            </table>
          </div>
        </details>
        <details>
          <summary>查看特征、回测规则及局限</summary>
          <p>
            自身销量使用末月值、近 3 月和 12 月均值、近 6
            月波动。日历使用目标月份的正弦、余弦。市场为当前能源范围内除本车外的在榜车系总销量和数量。{{
              data.price_break
            }}
            起的增量报价和历史报价分开处理。
          </p>
          <p>{{ data.protocol }}</p>
          <p>
            MAE 是绝对误差的平均值，RMSE 对大误差更敏感。WAPE
            用绝对误差之和除以实际销量之和，分母为零时不展示。sMAPE
            按各月实际与预测绝对值之和对误差归一化。
          </p>
        </details>
        <p class="note">{{ data.limitation }} 这些模型间的差异不能说明市场因素的因果影响。</p>
      </template>
    </div>
  </Modal>
</template>

<style scoped>
.insight {
  background: #eff4ff;
  padding: 15px 18px;
  border-radius: 12px;
  color: #204080;
}
.insight p {
  margin: 5px 0;
}
.insight small {
  color: #465e87;
}
.table-wrap {
  margin-top: 10px;
}
tbody th {
  padding: 0 6px;
  position: static;
  background: none;
  border-top: 1px solid var(--line-soft);
}
th button {
  background: none;
  border: 0;
  font-size: 13px;
  padding: 8px;
  min-height: 38px;
}
.active,
tr.active:hover {
  background: #eef3ff;
  color: var(--blue);
  font-weight: 600;
}
.active button {
  color: var(--blue);
}
.track {
  display: inline-block;
  width: clamp(35px, 7vw, 100px);
  height: 6px;
  margin-right: 12px;
  text-align: left;
  background: #e7edf8;
  border-radius: 5px;
  vertical-align: middle;
}
.track i {
  display: block;
  height: 100%;
  border-radius: 5px;
  background: #7d9eef;
}
.active .track i {
  background: var(--blue);
}
.market-inputs {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}
.market-inputs div {
  display: grid;
  gap: 3px;
}
.market-inputs span {
  font-size: 12px;
  color: var(--muted);
}
h3 svg {
  margin-right: 5px;
}
details p {
  margin-top: 8px;
  font-size: 13px;
  color: var(--muted);
}
.facts {
  margin-top: 10px;
}
.facts > div {
  padding: 10px 14px;
  flex-basis: 120px;
}
@media (max-width: 650px) {
  .market-inputs {
    grid-template-columns: 1fr;
    gap: 4px;
  }
  .market-inputs div {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
  }
  .segmented {
    width: 100%;
  }
  .segmented button {
    flex: 1;
    padding: 4px;
  }
  .track {
    display: none;
  }
  .insight {
    padding: 12px;
  }
  .insight .section-head {
    gap: 0;
  }
}
</style>
