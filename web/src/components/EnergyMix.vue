<script setup lang="ts">
import { computed, ref, watch } from 'vue'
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
  '#315fe0',
  '#20b59e',
  '#9c8aec',
  '#f6b658',
  '#619fdb',
  '#d4678a',
  '#58709a',
  '#97a8c8',
  '#897c5a',
  '#228596',
  '#ac78ac',
  '#e18b68',
  '#5b7194',
]
const focus = ref<number>()
const pinned = ref(0)
watch(
  () => props.distribution,
  () => {
    focus.value = undefined
    pinned.value = 0
  },
)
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
      gap: ratio === 100 ? 0 : Math.min(0.45, ratio * 0.14),
    }
    offset += ratio
    return item
  })
})
const current = computed(() => items.value[focus.value ?? pinned.value] || items.value[0])
</script>
<template>
  <section class="mix" :class="{ panel: !embedded, expanded }" id="energyBars">
    <header class="section-head">
      <h2>{{ title }}</h2>
      <small>{{ note }}</small>
    </header>
    <template v-if="total && current">
      <div class="composition">
        <div class="ring">
          <svg viewBox="0 0 120 120" aria-hidden="true">
            <circle
              v-for="(item, i) in items"
              :key="item.label"
              cx="60"
              cy="60"
              r="50"
              fill="none"
              pathLength="100"
              :stroke="item.color"
              :stroke-width="current === item ? 17 : 13"
              :stroke-dasharray="item.ratio - item.gap + ' ' + (100 - item.ratio + item.gap)"
              :stroke-dashoffset="-item.offset - item.gap / 2"
              @mouseenter="focus = i"
              @mouseleave="focus = undefined"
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
            <em>{{ marketShare(+item.ratio.toFixed(2), item.sales) }}</em>
            <strong v-if="item.count != null">{{ fmt(item.sales) }}</strong>
            <b v-else>{{ fmt(item.sales) }}</b>
          </button>
        </div>
      </div>
      <footer>
        <div>
          <b :style="{ color: current.color }">●</b> {{ current.label }} · {{ fmt(current.sales) }} 辆
          <template v-if="current.count != null"> · {{ fmt(current.count) }} 个车系</template>
        </div>
        <slot />
      </footer>
      <small v-if="items.some((item) => item.count == null)"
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
.mix h2 {
  font-size: 17px;
}
.mix .section-head {
  min-height: 36px;
}
.composition {
  display: flex;
  gap: 4cqw;
  align-items: center;
  flex: 1;
}
.ring {
  max-width: 246px;
  position: relative;
  display: grid;
  place-items: center;
  flex: 0 0 44%;
}
.ring svg {
  width: 100%;
  display: block;
}
.ring div {
  pointer-events: none;
  position: absolute;
  text-align: center;
  max-width: 64%;
}
.ring b,
.ring small {
  display: block;
}
.ring b {
  font-size: clamp(18px, 6cqw, 32px);
  font-weight: 680;
  letter-spacing: -0.045em;
  line-height: 1.25;
}
.ring small {
  font-size: 12px;
  margin-top: 3px;
  line-height: 1.35;
}
circle {
  transition: stroke-width 0.17s;
}
.mix-legend {
  display: grid;
  flex: 1;
  gap: 2px;
  min-width: 0;
}
.mix-legend button {
  display: grid;
  grid-template-columns: 9px minmax(0, 1fr) auto;
  grid-template-rows: auto auto;
  gap: 0 8px;
  padding: 7px 9px;
  width: 100%;
  border: none;
  background: transparent;
  font-size: 13px;
  font-weight: 520;
  min-height: 46px;
  text-align: left;
  border-radius: 8px;
}
.mix-legend button.selected,
.mix-legend button:hover {
  background: #f1f5ff;
  color: var(--ink);
}
.mix-legend i {
  width: 9px;
  height: 9px;
  border-radius: 3px;
}
.mix-legend span {
  overflow-wrap: anywhere;
  white-space: normal;
  line-height: 1.4;
}
.mix-legend strong,
.mix-legend b {
  grid-column: 2 / -1;
  font-size: 12px;
  font-weight: 450;
  color: #55647d;
}
.mix-legend em {
  font-weight: 620;
  font-style: normal;
  text-align: right;
}
footer {
  padding-top: 12px;
  border-top: 1px solid var(--line-soft);
  color: var(--muted);
  font-size: 12px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
}
footer b {
  margin-right: 3px;
}
@container (min-width: 780px) {
  .expanded .mix-legend {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    column-gap: 20px;
  }
}
@container (max-width: 445px) {
  .mix-legend button {
    font-size: 12px;
    column-gap: 6px;
    padding: 6px;
  }
  .composition {
    gap: 2cqw;
  }
  .ring {
    flex-basis: 40%;
  }
  .ring b {
    font-size: 5.5cqw;
  }
  .ring small {
    font-size: 11px;
  }
}
@container (max-width: 344px) {
  .composition {
    flex-direction: column;
    gap: 12px;
  }
  .ring {
    width: 164px;
    flex-basis: auto;
  }
  .ring b {
    font-size: 21px;
  }
  .mix-legend {
    width: 100%;
  }
  .mix-legend button {
    grid-template-columns: 9px minmax(0, 1fr) auto 54px;
    min-height: 36px;
  }
  .mix-legend strong,
  .mix-legend b {
    grid-column: 3;
    grid-row: 1;
    text-align: right;
  }
  .mix-legend em {
    grid-column: 4;
  }
}
</style>
