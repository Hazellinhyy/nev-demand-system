<script setup lang="ts">
import { computed } from 'vue'
import { ArrowDown, ArrowUp } from '@lucide/vue'

defineOptions({ name: 'SortTh' })
// 点击表头按该列排序；再次点击切换升序或降序。排序在接口完成，保证与导出结果一致。
const props = defineProps<{
  field: string
  label: string
  sort: string
  order: 'asc' | 'desc'
  numeric?: boolean
}>()
const emit = defineEmits<{ select: [field: string, numeric: boolean] }>()
const state = computed(() =>
  props.sort === props.field ? (props.order === 'asc' ? 'ascending' : 'descending') : 'none',
)
</script>

<template>
  <th class="sortable" :class="{ num: numeric }" :aria-sort="state">
    <button type="button" @click="emit('select', field, !!numeric)">
      {{ label }}
      <ArrowUp v-if="state === 'ascending'" :size="12" aria-hidden="true" />
      <ArrowDown v-else-if="state === 'descending'" :size="12" aria-hidden="true" />
    </button>
  </th>
</template>
