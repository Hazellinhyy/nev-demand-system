<script setup lang="ts">
import { computed, ref } from 'vue'
import LineChart from './LineChart.vue'
import type { QualityBlocks, IssueKind } from '../api/quality'
import { fmt, pct } from '../api/view'
import { useSession } from '../stores/session'

const props = defineProps<{ coverage: QualityBlocks['coverage']; expanded: boolean }>()
const emit = defineEmits<{ expand: [value: boolean]; records: [kind?: IssueKind, month?: string] }>()
const session = useSession()
const first = ref('')
const last = ref('')
const categories = computed(
  () =>
    [
      {
        name: '已识别',
        count: props.coverage.matched_rows,
        color: '#167d76',
        kind: null,
        help: '有明确能源依据，包含新能源和其他已识别动力。',
      },
      {
        name: '未匹配',
        count: props.coverage.unmatched_rows,
        color: '#bc6b1d',
        kind: 'unmatched',
        help: '当前月份缺少可关联的配置依据，不能用以后上市的配置倒填。',
      },
      {
        name: '多种能源待核验',
        count: props.coverage.pending_rows,
        color: '#486ab5',
        kind: 'pending',
        help: '同一车系存在多种动力，现有依据不足以拆分当月销量。',
      },
      {
        name: '未知',
        count: props.coverage.unknown_rows,
        color: '#727f97',
        kind: 'unknown',
        help: '能源字段空白、未注明或不在已知类别内。',
      },
    ] as const,
)
const selected = ref<number>()
function select(i: number) {
  selected.value = selected.value === i ? undefined : i
  if (i > 0) emit('expand', true)
}
const range = computed(() => {
  const rows = props.coverage.monthly.filter(
    (m) => (!first.value || m.month >= first.value) && (!last.value || m.month <= last.value),
  )
  const total = rows.reduce((s, m) => s + m.total_rows, 0)
  const matched = rows.reduce((s, m) => s + m.matched_rows, 0)
  const sorted = [...rows].sort(
    (a, b) => b.unclassified_rows - a.unclassified_rows || b.month.localeCompare(a.month),
  )
  const missing = props.coverage.missing_months.filter(
    (m) => (!first.value || m >= first.value) && (!last.value || m <= last.value),
  )
  return { rows: sorted, total, matched, missing, rate: total ? (100 * matched) / total : null }
})

const monthlyChart = computed(() => {
  const observed = new Map(range.value.rows.map((m) => [m.month, m]))
  const labels = [...observed.keys(), ...range.value.missing].sort()
  return {
    labels,
    series: [
      {
        name: '全部记录',
        color: '#658baa',
        values: labels.map((m) => observed.get(m)?.total_rows ?? null),
      },
      {
        name: '已识别',
        color: '#0a8879',
        values: labels.map((m) => observed.get(m)?.matched_rows ?? null),
      },
    ],
  }
})
</script>

<template>
  <section class="panel stack">
    <div v-if="coverage.total_rows" class="energy-grid">
      <div>
        <header class="section-head">
          <h2>逐月识别情况</h2>
          <small>{{ first || '最早月份' }} 至 {{ last || '最近月份' }}</small>
        </header>
        <LineChart v-bind="monthlyChart" id="coverageTrend" unit="条" />
      </div>
      <div class="stack segments">
        <header class="section-head">
          <h2>能源识别构成 · 全版</h2>
          <button
            id="showUnclassified"
            :aria-expanded="expanded"
            aria-controls="coverageBreakdown"
            @click="emit('expand', !expanded)"
          >
            {{ expanded ? '收起' : '查看' }}未分类原因与月份
          </button>
        </header>

        <div class="strip">
          <template v-for="(c, i) in categories" :key="c.name">
            <button
              v-if="c.count"
              :aria-label="c.name + ' ' + fmt(c.count) + ' 条'"
              :title="c.name + ' ' + fmt(c.count) + ' 条'"
              :style="{ flex: c.count, backgroundColor: c.color }"
              @click="select(i)"
            ></button>
          </template>
        </div>
        <div class="legend">
          <button
            v-for="(c, i) in categories"
            :key="c.name"
            :aria-pressed="selected === i"
            @click="select(i)"
          >
            <i :style="{ backgroundColor: c.color }"></i>{{ c.name }} <b>{{ fmt(c.count) }} 条</b
            ><small>{{ pct(Number(((100 * c.count) / coverage.total_rows).toFixed(2))) }}</small>
          </button>
        </div>
        <div v-if="selected != null" class="toolbar notice">
          {{ categories[selected].help }}
          <button
            v-if="session.analyst && categories[selected].kind"
            @click="emit('records', categories[selected].kind ?? undefined)"
          >
            核对该类记录
          </button>
        </div>
      </div>
    </div>
    <p v-else class="muted">当前版本暂无销量样本。</p>
    <div v-if="expanded" id="coverageBreakdown" class="stack">
      <div class="grid-2">
        <div>
          <h3>未分类原因 · 全版</h3>
          <p v-if="!coverage.unclassified_rows" class="muted">暂无未分类记录</p>
          <div v-for="r in coverage.reasons" :key="r.code" class="pair">
            <span>{{ r.label }}</span><b>{{ fmt(r.rows) }} 条</b>
          </div>
          <p class="muted">
            这些记录仍计入全量销量。缺少明确能源依据时无法判断其中有多少新能源销量，也不计入新能源预测样本。
          </p>
        </div>
        <div>
          <h3>受影响较多的车系 · 全版</h3>
          <div
            v-for="v in coverage.top_vehicles"
            :key="JSON.stringify([v.vehicle, v.maker])"
            class="pair"
          >
            <span>{{ v.vehicle }} · {{ v.maker }}</span
            ><b>{{ fmt(v.rows) }} 条</b>
          </div>
          <p class="muted">按车系及厂商列出至少有两条未分类记录的前五项。</p>
        </div>
      </div>
      <header class="section-head">
        <h3>按月核对</h3>
        <div class="toolbar">
          <select aria-label="区间起始月" id="fromMonth" v-model="first">
            <option value="">最早月份</option>
            <option v-for="r in coverage.monthly" :key="r.month" :disabled="!!last && r.month > last">
              {{ r.month }}
            </option>
          </select>
          至
          <select aria-label="区间结束月" id="toMonth" v-model="last">
            <option value="">最近月份</option>
            <option v-for="r in coverage.monthly" :key="r.month" :disabled="!!first && r.month < first">
              {{ r.month }}
            </option>
          </select>
        </div>
      </header>
      <p id="monthRange">
        所选区间共 {{ fmt(range.total) }} 条，已识别 {{ fmt(range.matched) }} 条，覆盖率
        {{
          range.rate == null ? '暂无样本' : pct(Number(range.rate.toFixed(2)))
        }}。按未分类记录数从多到少排列。
      </p>
      <p v-if="range.missing.length" class="notice">
        全版未观测月份（不补零） · {{ range.missing.join('、') }}
      </p>
      <div class="table-wrap months" v-if="range.total">
        <table>
          <thead>
            <tr>
              <th>月份</th>
              <th class="num">未分类（条）</th>
              <th>已识别 / 全部（条）</th>
              <th>覆盖率</th>
              <th v-if="session.analyst">核对</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="m in range.rows" :key="m.month">
              <td>{{ m.month }}</td>
              <td class="num">{{ fmt(m.unclassified_rows) }}</td>
              <td>{{ fmt(m.matched_rows) }} / {{ fmt(m.total_rows) }}</td>
              <td>
                <meter
                  min="0"
                  :max="m.total_rows"
                  :value="m.matched_rows"
                  aria-label="已识别行数"
                ></meter>
                {{ pct(m.match_rate) }}
              </td>
              <td v-if="session.analyst">
                <button v-if="m.unclassified_rows" @click="emit('records', 'unclassified', m.month)">
                  当月未分类
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
    <div class="toolbar">
      <small>覆盖率衡量可分类的记录占比，无法据此判断分类准确率、市场份额或预测效果。</small>
      <button v-if="session.analyst" id="issueRecords" class="push primary" @click="emit('records')">
        查看记录
      </button>
      <span v-else class="muted">分析员和管理员可查看记录明细。</span>
    </div>
  </section>
</template>

<style scoped>
.strip,
.legend,
.pair {
  display: flex;
  align-items: center;
}
.strip {
  overflow: hidden;
  border-radius: 6px;
  background: #e8edf4;
}
.strip button {
  border: 0;
  border-radius: 0;
  min-height: 18px;
  padding: 0;
}
.strip button:focus-visible {
  outline-offset: -3px;
}
.legend {
  gap: 5px;
  flex-direction: column;
}
.legend button {
  border-color: transparent;
  width: 100%;
  justify-content: flex-start;
  padding-inline: 4px;
  white-space: normal;
  text-align: left;
}
.legend button[aria-pressed='true'] {
  background: #eff8f5;
  border-color: #bbdcd6;
}
.legend i {
  width: 10px;
  height: 10px;
  border-radius: 3px;
}
.pair {
  justify-content: space-between;
  gap: 10px;
  padding: 8px 0;
  border-bottom: 1px solid var(--line);
}
.pair b {
  white-space: nowrap;
}
.months {
  max-height: 340px;
}
meter {
  width: 86px;
  vertical-align: middle;
}

.legend b {
  margin-left: auto;
  white-space: nowrap;
}
.legend small {
  text-align: right;
  min-width: 55px;
}
.energy-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.42fr) minmax(340px, 1fr);
  gap: 26px;
}
.segments {
  border-left: 1px solid var(--line);
  padding-left: 26px;
  align-self: start;
}
.segments .notice {
  font-size: 12px;
}
@media (max-width: 1100px) {
  .energy-grid {
    grid-template-columns: 100%;
    gap: 12px;
  }
  .segments {
    padding: 16px 0 0;
    border-top: 1px solid var(--line);
    border-left: 0;
  }
}
</style>
