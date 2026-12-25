<script setup lang="ts">
import { ChartColumn, Table2 } from '@lucide/vue'

defineOptions({ name: 'ViewToggle' })
// 图表与表格展示同一份接口数据，切换只改变呈现方式。
const view = defineModel<'chart' | 'table'>('view', { required: true })
</script>

<template>
  <div class="segmented" role="group" aria-label="展示方式">
    <button type="button" :aria-pressed="view === 'chart'" @click="view = 'chart'">
      <ChartColumn :size="14" />图表
    </button>
    <button type="button" :aria-pressed="view === 'table'" @click="view = 'table'">
      <Table2 :size="14" />表格
    </button>
  </div>
</template>
