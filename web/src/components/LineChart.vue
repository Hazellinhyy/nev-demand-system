<script setup lang="ts">
import { computed, ref, useId, onMounted, onBeforeUnmount, watch } from 'vue'
import { fmt } from '../api/view'

interface Series {
  name: string
  values: (number | null)[]
  color?: string
  dash?: boolean
  anchor?: number
}
const props = withDefaults(
  defineProps<{ labels: string[]; series: Series[]; unit?: string; movingAverage?: boolean }>(),
  {
    unit: '辆',
  },
)
const palette = ['#2959dc', '#0b998a', '#8870d9', '#d48130', '#cb4969', '#2280ac']
const averageVisible = ref(true)
// 月销量按自然月传入。三个连续月均已观测时才绘制该月的移动平均。
const averages = computed(() => {
  if (!props.movingAverage || props.series.length !== 1) return []
  return props.series[0].values.map((v, i, a) => {
    const previous = a[i - 1]
    const before = a[i - 2]
    if (v == null || previous == null || before == null) return null
    return (before + previous + v) / 3
  })
})
const showAverage = computed(() => averages.value.some((v) => v != null))
const lines = computed<Series[]>(() =>
  showAverage.value && averageVisible.value
    ? [...props.series, { name: '3 个月均线', values: averages.value, dash: true }]
    : props.series,
)

const fills = useId()
const host = ref<HTMLDivElement>()
const width = ref(560)
const hover = ref(-1)
let resize: ResizeObserver
onMounted(() => {
  resize = new ResizeObserver((entries) => {
    width.value = Math.max(225, entries[0].contentRect.width)
  })
  if (host.value) resize.observe(host.value)
})
onBeforeUnmount(() => resize.disconnect())
watch(
  () => props.labels,
  () => {
    hover.value = -1
  },
)

const colors = computed(() => lines.value.map((s, i) => s.color || palette[i % palette.length]))
const count = computed(() => props.labels.length)
const left = 53
const right = 30
const bottom = computed(() => (props.movingAverage && width.value > 460 ? 236 : 206))
const data = computed(() =>
  props.series.flatMap((s) => s.values).filter((v): v is number => v != null && Number.isFinite(v)),
)
const scale = computed(() => {
  const min = Math.min(0, ...data.value)
  const max = Math.max(0, ...data.value)
  const raw = (max - min || 1) / 4
  const unit = 10 ** Math.floor(Math.log10(raw))
  const step = ([1, 1.25, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find((n) => n >= raw / unit) || 10) * unit
  const lo = Math.floor(min / step) * step
  const hi = Math.max(lo + step, Math.ceil(max / step) * step)
  return {
    lo,
    hi,
    ticks: Array.from({ length: 1 + Math.round((hi - lo) / step) }, (_, i) => lo + i * step),
  }
})
function axis(n: number) {
  return Math.abs(n) >= 10000 ? fmt(n / 10000, 2) + '万' : fmt(n)
}
function x(i: number) {
  const ratio = count.value > 1 ? i / (count.value - 1) : 0.5
  return left + ratio * (width.value - left - right)
}
function y(v: number) {
  const { lo, hi } = scale.value
  return bottom.value - ((v - lo) / (hi - lo)) * (bottom.value - (props.movingAverage ? 32 : 16))
}
const ticks = computed(() => {
  const n = Math.min(count.value, Math.max(2, Math.floor((width.value - left - right) / 90) + 1))
  return Array.from({ length: n }, (_, i) => Math.round((i / Math.max(1, n - 1)) * (count.value - 1)))
})
const paths = computed(() =>
  lines.value.map((item) => {
    const segments: { d: string; start: number; end: number; height: number }[] = []
    item.values.forEach((v, i) => {
      if (v == null || !Number.isFinite(v) || i >= count.value) return
      const last = segments[segments.length - 1]
      const point = x(i) + ',' + y(v)
      if (!last || last.end !== i - 1) segments.push({ d: 'M' + point, start: i, end: i, height: y(v) })
      else {
        last.d += ' L' + point
        last.end = i
      }
    })
    return segments
  }),
)
const peak = computed(() => {
  if (!props.movingAverage || data.value.length < 2) return
  const value = Math.max(...data.value)
  if (value <= 0) return
  const index = props.series[0].values.indexOf(value)
  return { x: x(index), y: y(value), label: '峰值 ' + axis(value) }
})
function point(event: PointerEvent) {
  if (!host.value) return
  const ratio =
    (event.clientX - host.value.getBoundingClientRect().left - left) / (width.value - left - right)
  hover.value = Math.max(0, Math.min(count.value - 1, Math.round(ratio * (count.value - 1))))
}
function move(delta: number) {
  hover.value = Math.max(0, Math.min(count.value - 1, hover.value + delta))
}
</script>

<template>
  <div class="linechart" :class="{ market: movingAverage }" ref="host">
    <div v-if="!count || !data.length" class="placeholder">该范围内没有可绘制的数据</div>
    <template v-else>
      <div class="legend">
        <span v-for="(s, i) in series" :key="s.name"
          ><i :style="{ background: colors[i] }"></i>{{ s.name }}</span
        >
        <button
          v-if="showAverage"
          type="button"
          :aria-pressed="averageVisible"
          title="显示或隐藏当月与前两个月的平均销量"
          @click="averageVisible = !averageVisible"
        >
          <i></i>3 个月均线
        </button>
        <small>单位 · {{ unit }}</small>
      </div>
      <div
        class="plot"
        tabindex="0"
        role="group"
        aria-label="左右方向键逐月查看数值"
        @focus="hover < 0 && (hover = count - 1)"
        @blur="hover = -1"
        @keydown.left.prevent="move(-1)"
        @keydown.right.prevent="move(1)"
        @keydown.esc="hover = -1"
        @pointermove="point"
        @pointerdown="point"
        @pointerleave="$event.pointerType !== 'touch' && (hover = -1)"
      >
        <svg width="100%" :height="bottom + 36" aria-hidden="true">
          <defs>
            <linearGradient :id="fills" x1="0%" y1="0%" x2="0%" y2="100%">
              <stop offset="0%" :stop-color="colors[0]" stop-opacity=".21" />
              <stop offset="100%" :stop-color="colors[0]" stop-opacity=".02" />
            </linearGradient>
          </defs>
          <g v-for="n in scale.ticks" :key="n">
            <line
              :x1="left"
              :y1="y(n)"
              :x2="width - right + 8"
              :y2="y(n)"
              stroke="#dce4f0"
              :stroke-dasharray="n === 0 ? undefined : '3 4'"
            />
            <text :x="left - 8" :y="y(n) + 4" text-anchor="end">{{ axis(n) }}</text>
          </g>
          <text v-for="i in ticks" :key="i" :x="x(i)" :y="bottom + 22" text-anchor="middle">
            {{ labels[i] }}
          </text>
          <g v-for="(segments, i) in paths" :key="i">
            <g v-for="seg in segments" :key="seg.start">
              <path
                v-if="i === 0"
                :d="seg.d + ' L' + x(seg.end) + ',' + bottom + ' L' + x(seg.start) + ',' + bottom + ' Z'"
                :fill="'url(#' + fills + ')'"
              />
              <path
                :d="seg.d"
                fill="none"
                :stroke="colors[i]"
                :stroke-width="i === 0 && movingAverage ? 2.5 : 2"
                stroke-linecap="round"
                stroke-linejoin="round"
                :stroke-dasharray="lines[i].dash ? '5 4' : undefined"
              />
              <circle
                :cx="x(seg.end)"
                :cy="y(lines[i].values[seg.end]!)"
                r="3.5"
                :fill="colors[i]"
                stroke="#fff"
                stroke-width="1.25"
              />
            </g>
          </g>
          <g v-if="peak && hover < 0" class="peak">
            <circle :cx="peak.x" :cy="peak.y" r="9" :fill="colors[0]" fill-opacity=".14" />
            <circle
              :cx="peak.x"
              :cy="peak.y"
              r="4.5"
              :fill="colors[0]"
              stroke="#fff"
              stroke-width="1.5"
            />
            <text
              :x="Math.min(width - 62, Math.max(left + 58, peak.x))"
              :y="peak.y - 15"
              text-anchor="middle"
              :style="{ fill: colors[0] }"
            >
              {{ peak.label }}
            </text>
          </g>
          <g v-if="hover >= 0">
            <line
              :x1="x(hover)"
              y1="10"
              :x2="x(hover)"
              :y2="bottom"
              stroke="#547090"
              stroke-dasharray="4 3"
            />
            <template v-for="(s, i) in lines" :key="i">
              <circle
                v-if="s.values[hover] != null && hover !== s.anchor"
                :cx="x(hover)"
                :cy="y(s.values[hover]!)"
                r="4"
                :fill="colors[i]"
                stroke="#fff"
                stroke-width="1.5"
              />
            </template>
          </g>
        </svg>
        <div
          role="status"
          v-if="hover >= 0"
          class="tip"
          :style="
            x(hover) < width / 2
              ? { left: Math.min(x(hover) + 8, width - 175) + 'px' }
              : { right: Math.min(width - x(hover) + 8, width - 175) + 'px' }
          "
        >
          <b>{{ labels[hover] }}</b>
          <template v-for="(s, i) in series" :key="s.name">
            <div v-if="s.values[hover] != null && hover !== s.anchor">
              <i :style="{ background: colors[i] }"></i>{{ s.name }}
              <b>{{ fmt(s.values[hover]) }} {{ unit }}</b>
            </div>
          </template>
          <p v-if="averageVisible && averages[hover] != null">
            3 个月均线 <b>{{ fmt(averages[hover], 0) }} {{ unit }}</b>
          </p>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.linechart {
  min-width: 0;
  width: 100%;
  margin-top: 12px;
}
.plot {
  position: relative;
  cursor: crosshair;
  touch-action: pan-y;
}
.legend {
  display: flex;
  align-items: center;
  gap: 8px 16px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--muted);
  margin: 5px 0;
}
.legend small {
  margin-left: auto;
}
i {
  display: inline-block;
  border-radius: 50%;
  width: 8px;
  height: 8px;
  margin-right: 7px;
}
text {
  font-size: 11px;
  fill: #5d6e88;
  font-variant-numeric: tabular-nums;
}
.tip {
  background: #162742f5;
  position: absolute;
  top: 14px;
  color: #fff;
  border-radius: 9px;
  box-shadow: 0 6px 18px #12294424;
  padding: 10px 12px;
  min-width: 145px;
  max-width: 75%;
  font-size: 12px;
  line-height: 1.8;
  pointer-events: none;
}
.tip :is(div, p) {
  display: flex;
  align-items: center;
}
.tip :is(div, p) b {
  margin-left: auto;
  padding-left: 10px;
}
.market {
  margin-top: 5px;
  margin-bottom: 10px;
}
.market .legend {
  gap: 2px 16px;
}
.legend span {
  overflow-wrap: anywhere;
}
.market .legend i {
  width: 17px;
  height: 3px;
  border-radius: 2px;
}
.market .legend button {
  font-size: 12px;
  font-weight: 460;
  padding: 2px 4px;
  border: 0;
  gap: 0;
  color: var(--muted);
  min-height: 28px;
}
.market .legend button i {
  height: 0;
  border-top: 2px dashed #0b998a;
}
.market .legend button[aria-pressed='false'] i {
  border-color: var(--muted);
}
.market .legend button[aria-pressed='false'] {
  text-decoration: line-through;
}
.market text {
  font-size: 12px;
}
.peak text {
  font-weight: 650;
  stroke: white;
  stroke-width: 4px;
  paint-order: stroke;
}
</style>
