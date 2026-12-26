<script setup lang="ts">
import { nextTick, onScopeDispose, ref } from 'vue'
import { ChevronDown, Search, SlidersHorizontal } from '@lucide/vue'
import type { ReportFilters } from '../composables/useReportList'
import { versionTitle } from '../api/terms'

defineProps<{
  types: Record<string, string>
  versions: string[]
  algorithms?: { name: string }[]
  energies: string[]
  loading: boolean
  appliedCount: number
  changed: boolean
}>()
const filters = defineModel<ReportFilters>({ required: true })
const emit = defineEmits<{ apply: []; reset: [] }>()
const screen = window.matchMedia('(max-width: 829px)')
const compact = ref(screen.matches)
const expanded = ref(false)
const toggle = ref<HTMLButtonElement>()
const form = ref<HTMLFormElement>()

function resize() {
  // 调整窗口时保留正在编辑的内容和键盘焦点。
  if (screen.matches && form.value?.contains(document.activeElement)) expanded.value = true
  compact.value = screen.matches
}
screen.addEventListener('change', resize)
onScopeDispose(() => screen.removeEventListener('change', resize))

function collapse() {
  if (!compact.value) return
  expanded.value = false
  void nextTick(() => toggle.value?.focus())
}
function submit() {
  emit('apply')
  collapse()
}
function reset() {
  emit('reset')
  collapse()
}
</script>

<template>
  <section class="panel filter-panel">
    <div v-if="compact" class="toolbar">
      <button
        id="reportFilterToggle"
        type="button"
        class="filter-toggle"
        ref="toggle"
        aria-controls="reportFilterForm"
        :aria-expanded="expanded"
        @click="expanded = !expanded"
      >
        <SlidersHorizontal :size="16" aria-hidden="true" />筛选条件
        <span class="push">已应用 {{ appliedCount }} 项</span>
        <ChevronDown :size="16" aria-hidden="true" />
      </button>
      <button v-if="!expanded && (appliedCount || changed)" type="button" @click="reset">重置</button>
    </div>
    <form
      id="reportFilterForm"
      ref="form"
      v-show="!compact || expanded"
      class="filters"
      aria-label="报告筛选"
      @submit.prevent="submit"
      @keydown.esc="collapse"
    >
      <label
        >实验类型<select v-model="filters.kind">
          <option value="">全部类型</option>
          <option v-for="(label, key) in types" :key="key" :value="key">{{ label }}</option>
        </select></label
      >
      <label>车型<input v-model.trim="filters.vehicle" placeholder="车型关键字" /></label>
      <label
        >能源类型<select v-model="filters.energy_type">
          <option value="">全部筛选范围</option>
          <option v-for="entry in energies" :key="entry">{{ entry }}</option>
        </select></label
      >
      <label
        >记录算法<input
          v-model.trim="filters.algorithm"
          list="report-choices"
          placeholder="全部算法" /><datalist id="report-choices">
          <option v-for="a in algorithms" :key="a.name" :value="a.name" /></datalist
      ></label>
      <label>执行人<input v-model.trim="filters.username" placeholder="用户名" /></label>
      <label
        >保存日期起<input type="date" v-model="filters.date_from" :max="filters.date_to || undefined"
      /></label>
      <label
        >保存日期止<input type="date" v-model="filters.date_to" :min="filters.date_from || undefined"
      /></label>
      <label
        >数据版本<input
          v-model.trim="filters.version"
          list="report-versions"
          placeholder="选择或输入数据版本" /><datalist id="report-versions">
          <option v-for="key in versions" :key="key" :value="versionTitle(key)" /></datalist
      ></label>
      <div class="toolbar">
        <button class="primary" :disabled="loading"><Search :size="15" />筛选</button
        ><button type="button" @click="reset">重置</button>
      </div>
    </form>
    <p v-if="changed" class="note" role="status">
      筛选条件尚未应用。翻页和刷新沿用上次查询，点击“筛选”查看新结果。
    </p>
  </section>
</template>

<style scoped>
.filters {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(168px, 100%), 1fr));
  gap: 14px;
  align-items: end;
}
@media (min-width: 1230px) {
  .filters {
    grid-template-columns: repeat(5, minmax(0, 1fr));
  }
}
.filters :is(input, select) {
  width: 100% !important;
}

.note {
  margin-top: 10px;
}
@media (max-width: 829px) {
  .filter-panel {
    padding: 10px 14px;
  }
  .filter-toggle {
    flex: 1;
    justify-content: flex-start;
    padding-inline: 2px;
    background: none;
    border: none;
    font-size: 14px;
  }
  .filter-toggle .push {
    color: var(--muted);
    font-size: 12px;
    font-weight: 400;
  }
  .filter-toggle[aria-expanded='true'] svg:last-child {
    transform: rotate(180deg);
  }
  .filters {
    margin-top: 10px;
    padding: 14px 0 6px;
    border-top: 1px solid var(--line);
  }
  .filters label {
    min-width: 0;
  }
  .filters button {
    min-height: 40px;
  }
}
@media (max-width: 600px) {
  .filters {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px;
  }
  .filters .toolbar {
    grid-column: 1/-1;
  }
  .filters button {
    flex: 1;
  }
}
</style>
