<script setup lang="ts">
import type { MonthlyPoint } from '../api/market'
import { monthLabel } from '../api/terms'
import { fmt, signed } from '../api/view'

defineProps<{ monthly: MonthlyPoint[] }>()
</script>
<template>
  <div class="table-wrap" tabindex="0" role="region" aria-label="月度销量明细">
    <table>
      <thead>
        <tr>
          <th>月份</th>
          <th class="num">销量（辆）</th>
          <th class="num">环比</th>
          <th class="num">同比</th>
        </tr>
      </thead>
      <tbody id="monthlyTable">
        <tr v-for="point in [...monthly].reverse()" :key="point.month">
          <td>{{ monthLabel(point.month) }}</td>
          <td class="num">{{ fmt(point.sales) }}</td>
          <td class="num">{{ signed(point.mom) }}</td>
          <td class="num">{{ signed(point.yoy) }}</td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
<style scoped>
@media (max-width: 480px) {
  td,
  th {
    padding-inline: 6px;
    font-size: 12px;
  }
}
</style>
