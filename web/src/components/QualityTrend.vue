<script setup lang="ts">
import { computed, ref } from 'vue'
import LineChart from './LineChart.vue'
import type { QualityBlocks, IssueKind } from '../api/quality'
import { monthLabel } from '../api/terms'
import { fmt, pct } from '../api/view'
import { useSession } from '../stores/session'

const props = defineProps<{ coverage: QualityBlocks['coverage'] }>()
defineEmits<{ records: [kind: IssueKind, month: string] }>()
const session = useSession()
const first = ref('')
const last = ref('')
function resetRange() {
  first.value = ''
  last.value = ''
}
const metrics = {
  coverage: '能源识别覆盖率',
  missing: '核心字段缺失率',
  pending: '待核验记录数',
  samples: '有效样本数',
}
const metric = ref<keyof typeof metrics>('coverage')
const months = computed(() =>
  [...props.coverage.monthly.map((m) => m.month), ...props.coverage.missing_months].sort(),
)
const range = computed(() => {
  const selected = (month: string) =>
    (!first.value || month >= first.value) && (!last.value || month <= last.value)
  const rows = props.coverage.monthly.filter((m) => selected(m.month))
  const observed = new Map(rows.map((m) => [m.month, m]))
  const labels = months.value.filter(selected)
  const totals = rows.reduce(
    (s, m) => ({
      total: s.total + m.total_rows,
      matched: s.matched + m.matched_rows,
      cells: s.cells + m.total_cells,
      missing: s.missing + m.missing_cells,
    }),
    { total: 0, matched: 0, cells: 0, missing: 0 },
  )
  const sorted = [...rows].sort(
    (a, b) => b.unclassified_rows - a.unclassified_rows || b.month.localeCompare(a.month),
  )
  return {
    labels,
    sorted,
    observations: labels.map((m) => observed.get(m)),
    gaps: props.coverage.missing_months.filter(selected),
    ...totals,
  }
})
const chart = computed(() => {
  const { labels, observations } = range.value
  const name = metrics[metric.value]
  switch (metric.value) {
    case 'coverage':
      return {
        labels,
        unit: '%',
        series: [{ name, values: observations.map((m) => m?.match_rate ?? null) }],
      }
    case 'missing':
      return {
        labels,
        unit: '%',
        series: [{ name, color: '#a25825', values: observations.map((m) => m?.missing_rate ?? null) }],
      }
    case 'pending':
      return {
        labels,
        unit: '条',
        series: [
          { name, color: '#c3792c', values: observations.map((m) => m?.unclassified_rows ?? null) },
        ],
      }
    default:
      return {
        labels,
        unit: '条',
        series: [
          {
            name: '全部有效记录',
            color: '#658baa',
            values: observations.map((m) => m?.total_rows ?? null),
          },
          {
            name: '已识别能源',
            color: '#0a8879',
            values: observations.map((m) => m?.matched_rows ?? null),
          },
        ],
      }
  }
})
const percentage = (n: number, d: number) => (d ? pct(Number(((n * 100) / d).toFixed(2))) : '未评估')
</script>

<template>
  <section class="panel trend">
    <header class="section-head">
      <h2>数据质量变化趋势</h2>
      <select id="qualityMetric" v-model="metric" aria-label="质量趋势指标">
        <option v-for="(title, key) in metrics" :key="key" :value="key">{{ title }}</option>
      </select>
    </header>
    <div class="toolbar compact-controls">
      <select aria-label="区间起始月" id="fromMonth" v-model="first">
        <option value="">最早月份</option>
        <option v-for="m in months" :key="m" :value="m" :disabled="!!last && m > last">
          {{ monthLabel(m) }}
        </option>
      </select>
      至
      <select aria-label="区间结束月" id="toMonth" v-model="last">
        <option value="">最近月份</option>
        <option v-for="m in months" :key="m" :value="m" :disabled="!!first && m < first">
          {{ monthLabel(m) }}
        </option>
      </select>
      <button v-if="first || last" class="link" @click="resetRange">重置</button>
    </div>
    <LineChart v-bind="chart" id="coverageTrend" />
    <p id="monthRange">
      <template v-if="range.total">
        区间有效样本 <b>{{ fmt(range.total) }} 条</b> ·
        <template v-if="metric === 'missing'"
          >缺失 {{ fmt(range.missing) }} / {{ fmt(range.cells) }} 格 · 缺失率
          {{ percentage(range.missing, range.cells) }}</template
        >
        <template v-else-if="metric === 'pending'"
          >能源待核验 {{ fmt(range.total - range.matched) }} 条</template
        >
        <template v-else
          >已识别 {{ fmt(range.matched) }} 条 · 覆盖率
          {{ percentage(range.matched, range.total) }}</template
        >
      </template>
      <template v-else>所选月份暂无数据</template>
    </p>
    <p v-if="range.gaps.length" class="notice">
      缺少记录的月份为{{
        range.gaps.map((m) => monthLabel(m)).join('、')
      }}。图中保留断点，已观测到的零销量按实计入。
    </p>
    <details v-if="range.total">
      <summary>逐月明细 · 按待核验记录数排序</summary>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>月份</th>
              <th>待核验（条）</th>
              <th>已识别 / 有效（条）</th>
              <th>覆盖率</th>
              <th>缺失 / 全部（格）</th>
              <th>缺失率</th>
              <th>总销量（辆）</th>
              <th v-if="session.analyst">记录</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="m in range.sorted" :key="m.month">
              <td>{{ monthLabel(m.month) }}</td>
              <td class="num">{{ fmt(m.unclassified_rows) }}</td>
              <td class="num">{{ fmt(m.matched_rows) }} / {{ fmt(m.total_rows) }}</td>
              <td class="num">{{ pct(m.match_rate) }}</td>
              <td class="num">{{ fmt(m.missing_cells) }} / {{ fmt(m.total_cells) }}</td>
              <td class="num">{{ pct(m.missing_rate) }}</td>
              <td class="num">{{ fmt(m.total_sales) }}</td>
              <td v-if="session.analyst">
                <button
                  v-if="m.unclassified_rows"
                  class="link"
                  @click="$emit('records', 'unclassified', m.month)"
                >
                  当月待核验
                </button>
                <button
                  v-if="m.missing_cells"
                  class="link"
                  @click="$emit('records', 'missing', m.month)"
                >
                  缺失字段
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </details>
  </section>
</template>

<style scoped>
.trend {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.toolbar,
#monthRange {
  color: var(--muted);
  font-size: 12px;
}
#qualityMetric {
  min-height: 31px;
  padding-block: 5px;
}
.trend .toolbar {
  margin-top: 15px;
}
#monthRange {
  margin: auto 0 9px;
  padding-top: 9px;
  line-height: 1.7;
}
#monthRange b {
  color: var(--ink);
  font-weight: 600;
}
summary {
  font-size: 12px;
  color: var(--teal);
}
.table-wrap {
  max-height: 324px;
}
@media (max-width: 520px) {
  .trend .toolbar {
    gap: 6px;
  }
  .trend .toolbar select {
    padding-inline: 6px;
    min-height: 34px;
  }
  #qualityMetric {
    font-size: 12px;
    padding-inline: 6px;
  }
}
</style>
