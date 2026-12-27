<script setup lang="ts">
import { computed, ref } from 'vue'
import { ChevronDown, ChevronRight } from '@lucide/vue'
import type { QualityBlocks, IssueKind } from '../api/quality'
import { fmt, pct } from '../api/view'
import { useSession } from '../stores/session'

const props = defineProps<{
  coverage: QualityBlocks['coverage']
  anomalies: QualityBlocks['anomalies']
  expanded: boolean
}>()
const emit = defineEmits<{ expand: [value: boolean]; records: [kind?: IssueKind] }>()
const session = useSession()
const categories = computed(
  () =>
    [
      {
        name: '已识别',
        count: props.coverage.matched_rows,
        color: '#167d76',
        kind: null,
        help: '有明确能源依据，包含新能源和其他已识别动力类型。',
      },
      {
        name: '未匹配',
        count: props.coverage.unmatched_rows,
        color: '#c17b31',
        kind: 'unmatched',
        help: '当前月份缺少可关联的配置依据，后续上市的配置不用于推定此前月份的能源类型。',
      },
      {
        name: '多种能源待核验',
        count: props.coverage.pending_rows,
        color: '#526eae',
        kind: 'pending',
        help: '同一车系存在多种动力，现有依据不足以拆分当月销量。',
      },
      {
        name: '未知能源类别',
        count: props.coverage.unknown_rows,
        color: '#8393a0',
        kind: 'unknown',
        help: '能源信息为空、未注明或不属于已知类别。',
      },
    ] as const,
)
const selected = ref<number>()
function select(i: number) {
  selected.value = selected.value === i ? undefined : i
  if (i > 0) emit('expand', true)
}
const sorted = computed(() => [...props.anomalies].sort((a, b) => b.rows - a.rows))
const share = (count: number) =>
  props.coverage.total_rows ? (100 * count) / props.coverage.total_rows : 0
</script>

<template>
  <section class="panel stack" id="issueDistribution">
    <header class="section-head">
      <h2>数据异常分析</h2>
      <div class="toolbar">
        <button
          id="showUnclassified"
          :aria-expanded="expanded"
          aria-controls="coverageBreakdown"
          @click="emit('expand', !expanded)"
        >
          {{ expanded ? '收起' : '查看' }}未分类原因
          <ChevronDown :size="14" :class="{ rotate: expanded }" />
        </button>
        <button v-if="session.analyst" id="issueRecords" class="primary" @click="emit('records')">
          查看记录
        </button>
      </div>
    </header>
    <div>
      <h3>能源识别构成 <small>全部有效记录</small></h3>
      <div class="strip">
        <template v-for="(c, i) in categories" :key="c.name">
          <button
            v-if="c.count"
            :aria-pressed="selected === i"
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
          <span><i :style="{ backgroundColor: c.color }"></i>{{ c.name }}</span>
          <span
            ><b>{{ fmt(c.count) }} 条</b>
            <small>{{ pct(Number(share(c.count).toFixed(2))) }}</small></span
          >
        </button>
      </div>
      <div v-if="selected != null" class="toolbar notice">
        {{ categories[selected].help }}
        <button
          v-if="session.analyst && categories[selected].kind && categories[selected].count"
          class="link"
          @click="emit('records', categories[selected].kind ?? undefined)"
        >
          核对该类记录
        </button>
      </div>
    </div>
    <div v-show="expanded" id="coverageBreakdown" class="grid-2">
      <div>
        <h3>无法明确能源类型的原因</h3>
        <p v-if="!coverage.unclassified_rows" class="muted">暂无未分类记录</p>
        <div v-for="r in coverage.reasons" :key="r.code" class="pair">
          <span>{{ r.label }}</span><b>{{ fmt(r.rows) }} 条</b>
        </div>
        <p class="muted">按记录所属月份判断，无法确定其中有多少销量来自新能源汽车。</p>
      </div>
      <div>
        <h3>受影响较多的车系</h3>
        <p v-if="!coverage.top_vehicles.length" class="muted">暂无符合条件的车系</p>
        <div v-for="v in coverage.top_vehicles" :key="JSON.stringify([v.vehicle, v.maker])" class="pair">
          <span>{{ v.vehicle }} · {{ v.maker }}</span
          ><b>{{ fmt(v.rows) }} 条</b>
        </div>
        <p class="muted">按车系和厂商统计，列出至少有两条未分类记录的前五项。</p>
      </div>
    </div>
    <div>
      <h3>异常类型分布 <small>同一条记录可能涉及多项，数量和销量不宜相加。</small></h3>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>异常类型</th>
              <th class="num">影响记录（条）</th>
              <th>占有效记录</th>
              <th class="num">涉及销量（辆）</th>
              <th>对分析的影响与判断依据</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="a in sorted" :key="a.kind" :data-kind="a.kind">
              <td>
                <button v-if="session.analyst && a.rows" class="link" @click="emit('records', a.kind)">
                  {{ a.label }} <ChevronRight :size="14" />
                </button>
                <span v-else>{{ a.label }}</span>
                <small v-if="a.groups != null"> · {{ fmt(a.groups) }} 组</small>
              </td>
              <td class="num records">{{ fmt(a.rows) }}<small> 条记录</small></td>
              <td>
                <div class="share">
                  <div aria-hidden="true"><i :style="{ width: share(a.rows) + '%' }"></i></div>
                  {{ pct(Number(share(a.rows).toFixed(2))) }}
                </div>
              </td>
              <td class="num volume">{{ fmt(a.sales) }}<small> 辆</small></td>
              <td class="wrap">
                <details>
                  <summary>{{ a.impact }}</summary>
                  {{ a.rule }}
                </details>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="muted">
        序列缺月时，统计每个断点后的首条观测及其销量。多排名可能对应不同编号，不能直接认定为重复销量。
      </p>
    </div>
  </section>
</template>

<style scoped>
h3 {
  font-size: 14px;
}
h3 small {
  font-weight: 400;
  margin-left: 6px;
}
.strip,
.pair {
  display: flex;
  align-items: center;
}
.strip {
  overflow: hidden;
  border-radius: 5px;
  background: #e8edf4;
  margin: 12px 0 4px;
  gap: 2px;
}
.strip button {
  border: 0;
  border-radius: 0;
  min-height: 26px;
  padding: 0;
}
.strip button:focus-visible {
  outline-offset: -3px;
}
.rotate {
  transform: rotate(180deg);
}
.legend {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
}
.legend button {
  border-color: transparent;
  width: 100%;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 2px 5px;
  padding: 7px 5px;
  font-weight: 400;
  text-align: left;
}
.legend button[aria-pressed='true'] {
  background: #eff8f5;
  border-color: #bbdcd6;
}
.legend i {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 2px;
  margin-right: 6px;
}
.legend b {
  white-space: nowrap;
  font-weight: 600;
}
.legend small {
  margin-left: 4px;
}
#coverageBreakdown {
  background: #f6faf9;
  padding: 14px 18px;
  border-radius: 9px;
  column-gap: 42px;
}
.pair {
  justify-content: space-between;
  gap: 10px;
  padding: 7px 0;
  font-size: 13px;
  border-bottom: 1px solid var(--line);
}
.pair b {
  white-space: nowrap;
  font-weight: 550;
}
.muted {
  margin-top: 10px;
}
td .link {
  padding: 0;
  min-height: 0;
  font-size: 13px;
}
.share {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 9px;
  font-size: 12px;
  color: var(--muted);
}
.share div {
  background: #e7edef;
  width: 85px;
  border-radius: 4px;
}
.share i {
  display: block;
  height: 6px;
  background: #c78337;
  border-radius: 4px;
}
td.num small {
  display: none;
}
summary {
  font-weight: 450;
  color: var(--ink);
}
details {
  color: var(--muted);
  font-size: 13px;
}
details[open] > summary {
  margin-bottom: 5px;
}
@media (max-width: 1200px) {
  .legend {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 2px 15px;
  }
}
@media (max-width: 780px) {
  table,
  tbody {
    display: block;
    white-space: normal;
  }
  thead {
    position: absolute;
    width: 1px;
    height: 1px;
    clip-path: inset(50%);
    overflow: hidden;
  }
  tbody tr {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
    gap: 6px 12px;
    padding: 12px;
  }
  tbody tr + tr {
    border-top: 1px solid var(--line);
  }
  td {
    border: 0;
    padding: 0;
    align-self: center;
  }
  td:first-child {
    font-weight: 600;
  }
  td.records {
    text-align: left;
    grid-row: 2;
  }
  td.volume {
    grid-row: 2;
  }
  td.num small {
    display: inline;
  }
  .share div {
    flex: 1;
  }
  td.wrap {
    grid-column: 1 / -1;
    max-width: none;
  }
  details summary {
    font-size: 12px;
    color: var(--muted);
  }
}
@media (max-width: 620px) {
  .legend button {
    display: grid;
  }
  .legend button span + span {
    padding-left: 14px;
  }
  #coverageBreakdown {
    padding-inline: 12px;
  }
  h3 small {
    display: block;
    margin-left: 0;
  }
}
</style>
