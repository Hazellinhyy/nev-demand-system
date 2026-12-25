<script setup lang="ts">
import { computed } from 'vue'
import { ChevronLeft, ChevronRight } from '@lucide/vue'

const props = defineProps<{ page: number; total: number; disabled: boolean; sizes?: number[] }>()
const size = defineModel<number>('pageSize', { required: true })
defineEmits<{ go: [page: number] }>()
const pages = computed(() => Math.max(1, Math.ceil(props.total / size.value)))
</script>

<template>
  <nav class="toolbar compact-controls" aria-label="列表分页">
    <label
      >每页条数
      <select v-model.number="size" :disabled="disabled">
        <option v-for="value in sizes ?? [20, 50, 100]" :key="value">{{ value }}</option>
      </select>
    </label>
    <button
      class="push"
      :disabled="disabled || page <= 1"
      aria-label="上一页"
      @click="$emit('go', page - 1)"
    >
      <ChevronLeft :size="15" /><span>上一页</span>
    </button>
    <span aria-live="polite"
      >第 <b>{{ page }}</b> / {{ pages }} 页</span
    >
    <button :disabled="disabled || page >= pages" aria-label="下一页" @click="$emit('go', page + 1)">
      <span>下一页</span><ChevronRight :size="15" />
    </button>
  </nav>
</template>

<style scoped>
nav.toolbar {
  font-size: 12px;
  color: var(--muted);
  align-items: center;
}
label {
  font-size: 12px;
  color: inherit;
  font-weight: 400;
  align-items: center;
  flex-direction: row;
}
b {
  color: var(--ink);
}
button {
  gap: 2px;
}
@media (max-width: 500px) {
  button span {
    display: none;
  }
  button {
    min-height: 34px;
    min-width: 34px;
  }
}
</style>
