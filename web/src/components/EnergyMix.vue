<script setup lang="ts">
import { computed, ref } from 'vue'
import { fmt, marketShare } from '../api/view'
import Feedback from './Feedback.vue'

const props = withDefaults(
  defineProps<{
    distribution: { labels: string[]; sales: number[]; vehicles: number[] }
    expanded: boolean
    embedded?: boolean
    title?: string
    note?: string
  }>(),
  { title: '能源结构', note: '全部能源 · 累计销量（辆）' },
)
const colors = [
  '#126e69',
  '#6d94b3',
  '#e4a754',
  '#30bfa1',
  '#405784',
  '#9b85bb',
  '#b96351',
  '#608465',
  '#cb85a4',
  '#889bac',
  '#ce8651',
  '#516e7e',
  '#80519e',
]
const focus = ref<number>()
const pinned = ref(0)
const total = computed(() => props.distribution.sales.reduce((a, b) => a + b, 0))
const items = computed(() => {
  const d = props.distribution
  const size = props.expanded ? d.labels.length : Math.min(7, d.labels.length)
  const labels = d.labels.slice(0, size)
  const sales = d.sales.slice(0, size)
  if (size < d.labels.length) {
    labels.push('其余类别')
    sales.push(d.sales.slice(size).reduce((a, b) => a + b, 0))
  }
  let offset = 0
  return labels.map((label, i) => {
    const ratio = total.value ? (100 * sales[i]) / total.value : 0
    const item = {
      label,
      sales: sales[i],
      count: i < size ? d.vehicles[i] : null,
      color: colors[i % colors.length],
      offset,
      ratio,
    }
    offset += ratio
    return item
  })
})
const current = computed(() => items.value[focus.value ?? pinned.value] || items.value[0])
</script>
<template>
  <section class="mix" :class="{ panel: !embedded }" id="energyBars">
    <header class="section-head">
      <h2>{{ title }}</h2>
      <small>{{ note }}</small>
    </header>
    <template v-if="total && current">
      <div class="composition">
        <div class="ring">
          <svg viewBox="0 0 120 120" aria-hidden="true">
            <circle
              v-for="item in items"
              :key="item.label"
              cx="60"
              cy="60"
              r="50"
              fill="none"
              pathLength="100"
              :stroke="item.color"
              :stroke-width="current === item ? 15 : 11"
              :stroke-dasharray="item.ratio + ' ' + (100 - item.ratio)"
              :stroke-dashoffset="-item.offset"
              transform="rotate(-90 60 60)"
            />
          </svg>
          <div aria-live="polite">
            <b>{{ marketShare(+current.ratio.toFixed(2), current.sales) }}</b><small>{{
              current.label
            }}</small>
          </div>
        </div>
        <div class="mix-legend">
          <button
            v-for="(item, i) in items"
            :key="item.label"
            :class="{ bar: item.count != null, selected: item === current }"
            :aria-pressed="pinned === i"
            @focus="focus = i"
            @blur="focus = undefined"
            @mouseenter="focus = i"
            @mouseleave="focus = undefined"
            @click="pinned = i"
          >
            <i :style="{ background: item.color }"></i>
            <span>{{ item.label }}</span>
            <strong v-if="item.count != null">{{ fmt(item.sales) }}</strong>
            <b v-else>{{ fmt(item.sales) }}</b>
          </button>
        </div>
      </div>
      <footer>
        <b :style="{ color: current.color }">●</b> {{ current.label }} · {{ fmt(current.sales) }} 辆
        <template v-if="current.count != null"> · {{ fmt(current.count) }} 个车系</template>
      </footer>
      <small v-if="distribution.labels.length > items.length"
        >其余类别合并展示，占比以当前筛选的全部销量计算。</small
      >
    </template>
    <Feedback v-else :empty="true" />
  </section>
</template>
<style scoped>
.mix {
  display: flex;
  flex-direction: column;
  gap: 12px;
  container-type: inline-size;
}
.composition {
  display: flex;
  gap: 10px;
  align-items: center;
  flex: 1;
}
.ring {
  max-width: 242px;
  position: relative;
  display: grid;
  place-items: center;
  flex: 0 0 39%;
}
.ring svg {
  width: 100%;
  display: block;
}
.ring div {
  position: absolute;
  text-align: center;
  max-width: 72%;
}
.ring b,
.ring small {
  display: block;
}
.ring b {
  font-size: clamp(17px, 5cqw, 26px);
  letter-spacing: -0.04em;
}
.ring small {
  font-size: 11px;
}
circle {
  transition: stroke-width 0.18s;
}
.mix-legend {
  flex: 1;
  min-width: 0;
}
.mix-legend button {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 5px 7px;
  width: 100%;
  border: none;
  background: transparent;
  font-size: 12px;
  font-weight: 450;
  min-height: 32px;
}
.mix-legend button.selected {
  background: #edf6f5;
}
.mix-legend i {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}
.mix-legend span {
  overflow-wrap: anywhere;
  white-space: normal;
  text-align: left;
  line-height: 1.25;
}
.mix-legend strong,
.mix-legend b {
  margin-left: auto;
  font-weight: 610;
}
footer {
  padding-top: 10px;
  border-top: 1px solid var(--line);
  color: var(--muted);
  font-size: 12px;
}
@container (max-width:365px) {
  .composition {
    flex-direction: column;
  }
  .ring {
    width: 152px;
    flex-basis: auto;
  }
  .mix-legend {
    width: 100%;
  }
}
</style>
