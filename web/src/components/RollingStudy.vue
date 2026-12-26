<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowDownToLine } from '@lucide/vue'
import { download } from '../api'
import { fmt, pct, useAction, useLoad } from '../api/view'
import type { Scoring } from '../api/validation'
import Feedback from './Feedback.vue'
import LineChart from './LineChart.vue'

const labels = {
  stable: '稳健推荐',
  legacy: '原八模型选优',
  weighted: '季节修正加权均值',
  average: '三个月移动平均',
  seasonal: '去年同期',
}
type Method = keyof typeof labels
const methods = Object.keys(labels) as Method[]
interface Summary {
  eligible: number
  paired: number
  vehicles: number
  missing: number
  failed: number
  points: number
  wins: number
  losses: number
  covered: number
  choices: Record<string, number>
  scores: Record<Method, Scoring>
  without_legacy: Record<'stable' | 'average', Scoring>
}
interface Archive {
  windows: (Summary & { origin: string; months: string[] })[]
  summary: Summary
}
const path = '/api/forecast/recommendation/windows'
const { data, load, error, loading } = useLoad<Archive>()
const { perform, problem, busy } = useAction()
const period = ref('')
const summary = computed(
  () => data.value?.windows.find((w) => w.origin === period.value) ?? data.value?.summary,
)
const ranking = computed(() => {
  const s = summary.value
  return s ? methods.map((k) => ({ key: k, ...s.scores[k] })).sort((a, b) => a.mae - b.mae) : []
})
const comparison = ref<Exclude<Method, 'stable'>>('average')
const windowsWon = computed(
  () => data.value?.windows.filter((w) => w.scores.stable.mae < w.scores[comparison.value].mae).length,
)
const chart = computed(() => ({
  labels: (data.value?.windows ?? []).map((w) => w.origin),
  series: (['stable', comparison.value] as Method[]).map((k, i) => ({
    name: labels[k],
    dash: i === 1,
    values: (data.value?.windows ?? []).map((w) => w.scores[k].mae),
  })),
}))
const fetchArchive = () => load(path)
function toggle(e: Event) {
  if ((e.target as HTMLDetailsElement).open && !data.value && !loading.value) void fetchArchive()
}
const save = () => perform((signal) => download(path, 'nev_rolling_windows.json', signal))
</script>
<template>
  <details id="rollingStudy" class="panel" @toggle="toggle">
    <summary>九期滚动检验 · 新旧推荐规则与固定模型对照</summary>
    <Feedback :loading="loading" :error="error" :on-retry="fetchArchive" />
    <div v-if="data && summary" class="stack study">
      <header class="section-head">
        <div>
          <h2>三个月预测的历史表现</h2>
          <p class="note">
            固定实验 · 各期重新筛选车系、拟合与选模。检验月份从 {{ data.windows[0]?.months[0] }} 至
            {{ data.windows.at(-1)?.months.at(-1) }}，每期三个月，互不重叠。与当前车型和版本筛选无关。
          </p>
        </div>
        <button type="button" @click="save" :disabled="busy">
          <ArrowDownToLine :size="15" />下载逐车预测与实绩
        </button>
      </header>
      <Feedback :error="problem" />
      <div class="toolbar">
        <label
          >曲线对照<select id="windowComparator" v-model="comparison">
            <option v-for="k in methods.filter((k) => k !== 'stable')" :key="k" :value="k">
              {{ labels[k] }}
            </option>
          </select></label
        >
        <span class="note"
          >横轴为训练截止月。共 {{ data.windows.length }} 期，稳健推荐在 {{ windowsWon }} 期的 MAE 低于{{
            labels[comparison]
          }}。</span
        >
      </div>
      <LineChart id="windowChart" v-bind="chart" unit="辆" />
      <header class="section-head">
        <h3>同一批样本的误差 <small>数值越低越好</small></h3>
        <label
          >统计窗口<select id="windowPeriod" v-model="period">
            <option value="">全部窗口合并</option>
            <option v-for="w in data.windows" :key="w.origin" :value="w.origin">
              {{ w.months[0] }} 至 {{ w.months.at(-1) }}
            </option>
          </select></label
        >
      </header>
      <p class="note" id="windowSample">
        共 {{ fmt(summary.eligible) }} 个车系与起点组合。缺实绩或无法唯一匹配
        {{ summary.missing }} 个，拟合未完成 {{ summary.failed }} 个。五种方法共同配对
        {{ fmt(summary.paired) }} 个组合，覆盖 {{ summary.vehicles }} 个不同车系，共
        {{ fmt(summary.points) }} 个车系月。同一车系可跨期出现。
      </p>
      <div class="table-wrap">
        <table>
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
          <tbody id="windowScores">
            <tr v-for="r in ranking" :key="r.key">
              <td>{{ labels[r.key] }}</td>
              <td class="num">{{ fmt(r.mae) }}</td>
              <td class="num">{{ fmt(r.rmse) }}</td>
              <td class="num">{{ pct(r.mape) }}</td>
              <td class="num">{{ pct(r.smape) }}</td>
              <td class="num">{{ pct(r.wape) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="notice">
        当前统计窗口内，<strong>{{ labels[ranking[0].key] }}</strong> 的总体 MAE
        最低。逐车逐期对比三个月移动平均，稳健推荐在 {{ summary.wins }} 个组合误差更低，{{
          summary.paired - summary.wins - summary.losses
        }}
        个持平，{{ summary.losses }} 个更高。
      </p>
      <details>
        <summary>查看选模分布、样本差异与检验限制</summary>
        <p class="note">
          稳健推荐仅在候选每折误差更小且合并降幅至少为 10% 时替换季节修正加权均值。各算法选用次数如下。
        </p>
        <div class="toolbar">
          <span class="tag" v-for="(n, k) in summary.choices" :key="k">{{ k }} · {{ n }}</span>
        </div>
        <p>
          只要求稳健推荐与移动平均可以配对时，共 {{ fmt(summary.covered) }} 个组合，二者 MAE 分别为
          {{ fmt(summary.without_legacy.stable.mae) }} 辆与
          {{ fmt(summary.without_legacy.average.mae) }} 辆。
        </p>
        <p class="note">
          取连续至少 17
          个月、截止月仍有销量记录且身份唯一的新能源样本。每期使用此前连续三折选模。后续按车系和厂商唯一匹配新能源实绩。MAPE
          略过零销量月，低销量可能放大百分比。WAPE
          为总绝对误差除以总实绩。历史分类含回溯核验，结果不能保证未来表现。
        </p>
      </details>
    </div>
  </details>
</template>
<style scoped>
.study {
  margin-top: 16px;
}
</style>
