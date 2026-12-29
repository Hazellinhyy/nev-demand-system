<script setup lang="ts">
import { computed, nextTick, onScopeDispose, ref, watch } from 'vue'
import { RotateCcw, Search, X } from '@lucide/vue'
import { DEFAULT_ENERGY, useSession } from '../stores/session'
import { query } from '../api'
import { presetStart, type Candidate } from '../api/market'
import type { MarketPreset } from '../composables/useMarketPeriod'
import { useLoad } from '../api/view'

defineOptions({ name: 'ScopeBar' })

const preset = defineModel<MarketPreset>('preset', { required: true })
const start = defineModel<string>('start', { required: true })
const end = defineModel<string>('end', { required: true })
const maker = defineModel<string>('maker', { required: true })
const vehicle = defineModel<string>('vehicle', { required: true })
const props = defineProps<{ months: string[]; makers: string[]; hasSearch?: boolean }>()
const emit = defineEmits<{ reset: [] }>()
const session = useSession()
const draft = ref(vehicle.value)
const vehicleInput = ref<HTMLInputElement>()
const presets: { value: MarketPreset; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: '12', label: '近 12 个月' },
  { value: '36', label: '近 36 个月' },
  { value: 'custom', label: '自定义' },
]
const startMonth = ref<HTMLSelectElement>()
const dateOptions = computed(() =>
  [...new Set([...props.months, start.value, end.value].filter(Boolean))].sort(),
)
function setPreset(value: MarketPreset, event: MouseEvent) {
  const previous = preset.value
  preset.value = value
  if (value === 'custom') {
    if (previous !== 'custom') {
      if (!start.value) start.value = presetStart('12', props.months)
      if (!end.value) end.value = props.months.at(-1) || ''
    }
    if (!event.detail) void nextTick(() => startMonth.value?.focus())
    return
  }
  start.value = presetStart(value, props.months)
  end.value = ''
}
const active = computed(
  () =>
    props.hasSearch ||
    preset.value !== 'all' ||
    draft.value ||
    vehicle.value ||
    maker.value ||
    start.value ||
    end.value ||
    session.energy !== DEFAULT_ENERGY,
)
const { data, loading, error, load, reset: cancelSearch } = useLoad<{ items: Candidate[] }>()
const open = ref(false)
const selected = ref(-1)
// 此处应用的是车系名称。身份分列留给榜单和详情，避免多个候选看似可单选却落到同一范围。
const items = computed(() => {
  const names = new Map<string, string>()
  for (const item of data.value?.items ?? []) {
    names.set(
      item.vehicle,
      names.has(item.vehicle) || item.ambiguous
        ? '按名称汇总，可在车型排行查看分项'
        : item.maker + ' · ' + item.energy_type,
    )
  }
  return Array.from(names, ([vehicle, description]) => ({ vehicle, description }))
})
function search() {
  return load(
    '/api/vehicles' +
      query({
        energy_type: session.energy,
        start: start.value,
        end: end.value,
        maker: maker.value,
        q: draft.value.trim(),
        limit: 12,
      }),
  )
}
let timer: number
watch(vehicle, (next) => (draft.value = next))
watch([open, draft, start, end, maker, () => session.energy], () => {
  selected.value = -1
  window.clearTimeout(timer)
  cancelSearch()
  if (open.value) timer = window.setTimeout(search, 180)
})
onScopeDispose(() => window.clearTimeout(timer))
function apply(name = draft.value.trim()) {
  draft.value = vehicle.value = name
  open.value = false
}
function leave(event: FocusEvent) {
  if (!(
    event.currentTarget instanceof HTMLElement &&
    event.relatedTarget instanceof Node &&
    event.currentTarget.contains(event.relatedTarget)
  ))
    close()
}
function close() {
  open.value = false
  draft.value = vehicle.value
}
function clearVehicle() {
  // 清空后按钮随即移除，把焦点交回输入框并关闭候选。
  vehicleInput.value?.focus()
  apply('')
}
function navigateOptions(event: KeyboardEvent) {
  // 输入法选字期间保留原生方向键、回车和 Escape。
  if (event.isComposing) return
  if (event.key === 'Escape') close()
  else if (event.key === 'Enter') apply(items.value[selected.value]?.vehicle)
  else if (event.key === 'ArrowDown') move(1)
  else if (event.key === 'ArrowUp') move(-1)
  else return
  event.preventDefault()
}
function move(direction: number) {
  open.value = true
  if (!items.value.length) return
  const count = items.value.length
  selected.value =
    selected.value < 0 && direction < 0 ? count - 1 : (selected.value + direction + count) % count
  document.getElementById('scope-option-' + selected.value)?.scrollIntoView({ block: 'nearest' })
}
function reset() {
  preset.value = 'all'
  start.value = end.value = maker.value = ''
  session.energy = DEFAULT_ENERGY
  apply('')
  emit('reset')
}
</script>

<template>
  <section class="filter-bar" id="marketFilters" aria-label="筛选条件">
    <div class="period-field">
      <div class="segmented" role="group" aria-label="时间范围">
        <button
          v-for="item in presets"
          :key="item.value"
          type="button"
          :disabled="item.value !== 'all' && !months.length"
          :aria-pressed="preset === item.value"
          @click="setPreset(item.value, $event)"
        >
          {{ item.label }}
        </button>
      </div>
    </div>
    <label>
      <select id="energyFilter" v-model="session.energy" aria-label="能源类型">
        <option v-for="t in session.filters.length ? session.filters : [session.energy]" :key="t">
          {{ t }}
        </option>
      </select>
    </label>
    <label>
      <select v-model="maker" aria-label="厂商">
        <option value="">全部厂商</option>
        <option v-if="maker && !makers.includes(maker)" :value="maker">{{ maker }}</option>
        <option v-for="name in makers" :key="name" :value="name">{{ name }}</option>
      </select>
    </label>
    <div class="vehicle-field" @focusout="leave">
      <div class="vehicle-input">
        <Search :size="15" aria-hidden="true" />
        <input
          ref="vehicleInput"
          id="scopeVehicle"
          aria-label="车型"
          v-model="draft"
          role="combobox"
          aria-autocomplete="list"
          :aria-expanded="open"
          :aria-controls="open ? 'scopeVehicleOptions' : undefined"
          :aria-activedescendant="open && selected >= 0 ? 'scope-option-' + selected : undefined"
          placeholder="搜索车型，如 Model Y"
          maxlength="100"
          autocomplete="off"
          @focus="open = true"
          @click="open = true"
          @input="open = true"
          @keydown="navigateOptions"
        />
        <button
          v-if="draft || vehicle"
          type="button"
          class="icon clear"
          aria-label="清除车型"
          @click="clearVehicle"
        >
          <X :size="14" />
        </button>
        <div
          v-if="open"
          id="scopeVehicleOptions"
          role="listbox"
          aria-label="车型候选"
          class="suggestions"
        >
          <div class="muted" v-if="loading || (!data && !error)" role="status">正在检索车型…</div>
          <div class="muted" v-else-if="error" role="alert">
            {{ error }}<button class="link" @click="search">重试</button>
          </div>
          <div class="muted" v-else-if="!items.length" role="status">
            当前范围未找到车型，请调整关键词或筛选条件。
          </div>
          <button
            v-for="(item, i) in items"
            :key="i"
            :id="'scope-option-' + i"
            role="option"
            type="button"
            tabindex="-1"
            :aria-selected="i === selected"
            @mousedown.prevent
            @click="apply(item.vehicle)"
          >
            <span>{{ item.vehicle }}</span>
            <small>{{ item.description }}</small>
          </button>
        </div>
      </div>
    </div>
    <button type="button" id="resetFiltersBtn" :disabled="!active" @click="reset">
      <RotateCcw :size="14" />重置
    </button>
    <div v-if="preset === 'custom'" class="range" role="group" aria-label="自定义月份">
      <select ref="startMonth" v-model="start" aria-label="起始月份">
        <option value="">最早月份</option>
        <option v-for="m in dateOptions" :key="m" :value="m" :disabled="!!end && m > end">
          {{ m }}
        </option>
      </select>
      <span class="muted">至</span>
      <select v-model="end" aria-label="结束月份">
        <option value="">最近月份</option>
        <option v-for="m in dateOptions" :key="m" :value="m" :disabled="!!start && m < start">
          {{ m }}
        </option>
      </select>
      <small>切换数据版本后保留指定月份，未指定的边界随版本变化。</small>
    </div>
  </section>
</template>

<style scoped>
.filter-bar {
  display: grid;
  scroll-margin-top: 80px;
  grid-template-columns:
    minmax(322px, 1.28fr) minmax(138px, 0.66fr) minmax(140px, 0.75fr) minmax(190px, 1fr)
    auto;
  gap: 12px;
  align-items: center;
}
.period-field,
.vehicle-field {
  display: grid;
  min-width: 0;
}
.period-field {
  margin-right: clamp(0px, 2vw, 30px);
}
.segmented {
  border: 1px solid #e2e7f1;
  background: #e9edf5;
  padding: 3px;
  min-height: 40px;
  border-radius: 11px;
}
.segmented button {
  flex: auto;
  font-size: 13px;
  padding-inline: 7px;
  color: #475571;
  border-radius: 8px;
}
.segmented button[aria-pressed='true'] {
  color: #224ec8;
  box-shadow: 0 1px 4px #16284d18;
}
.filter-bar select,
#scopeVehicle,
#resetFiltersBtn {
  height: 40px;
  border-radius: 10px;
}
.filter-bar label {
  position: relative;
}
.filter-bar label::after {
  position: absolute;
  content: '';
  right: 15px;
  top: calc(50% - 5px);
  width: 7px;
  height: 7px;
  border-right: 1.5px solid #53647d;
  border-bottom: 1.5px solid #53647d;
  transform: rotate(45deg);
  pointer-events: none;
}
.filter-bar label select {
  appearance: none;
  padding-right: 30px;
  text-overflow: ellipsis;
}
#resetFiltersBtn {
  font-size: 13px;
  color: var(--muted);
  padding-inline: 11px;
}
.filter-bar select:hover,
#scopeVehicle:hover {
  border-color: #9eb3f3;
}
.range {
  grid-column: 1/-1;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.range select {
  width: 126px;
}
.vehicle-input {
  position: relative;
  display: flex;
  align-items: center;
  min-width: 0;
}
.vehicle-input > svg {
  position: absolute;
  left: 10px;
  color: var(--muted);
  pointer-events: none;
}
#scopeVehicle {
  width: 100%;
  padding-inline: 32px;
}
.vehicle-input .clear {
  position: absolute;
  right: 2px;
}
.suggestions {
  position: absolute;
  top: calc(100% + 5px);
  left: 0;
  width: max(100%, 245px);
  max-height: min(300px, 45vh);
  overflow-y: auto;
  background: white;
  z-index: 5;
  box-shadow: 0 8px 26px #112c4026;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  padding: 5px;
}
.suggestions button[role='option'] {
  border: none;
  display: block;
  width: 100%;
  text-align: left;
  white-space: normal;
  overflow-wrap: anywhere;
}
.suggestions .muted {
  padding: 8px;
}
.suggestions small {
  display: block;
  font-weight: 400;
}
.suggestions [aria-selected='true'] {
  background: #edf3ff;
}

@media (max-width: 1080px) {
  .period-field {
    margin-right: 0;
  }
  .filter-bar {
    gap: 9px;
    grid-template-columns: auto minmax(130px, 0.7fr) minmax(124px, 0.8fr) minmax(170px, 1fr) auto;
  }
  .segmented button {
    padding-inline: 7px;
    font-size: 12px;
  }
}
@media (max-width: 935px) {
  .filter-bar {
    grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr) minmax(140px, 1fr) auto;
  }
  .period-field {
    grid-column: 1/3;
  }
  .filter-bar > label:nth-child(2) {
    grid-column: 3/-1;
  }
  .vehicle-field {
    grid-column: 2/4;
  }
}
@media (max-width: 610px) {
  .filter-bar {
    grid-template-columns: minmax(0, 1fr) minmax(0, 0.54fr) auto;
  }
  .period-field {
    grid-column: 1/-1;
  }
  .filter-bar > label:nth-child(2) {
    grid-column: 1/2;
  }
  .filter-bar > label:nth-child(3) {
    grid-column: 2/-1;
  }
  .vehicle-field {
    grid-column: 1/3;
  }
  .filter-bar select,
  #scopeVehicle,
  #resetFiltersBtn {
    height: 37px;
  }
  .segmented button {
    padding-inline: 4px;
  }
  .suggestions {
    width: min(310px, 84vw);
  }
  .range select {
    width: calc(50% - 18px);
  }
}
</style>
