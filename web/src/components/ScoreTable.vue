<script setup lang="ts">
import { fmt } from '../api/view'
import { researchLabel, type Score } from '../api/research'
defineProps<{ rows: Score[] }>()
const percent = (x?: number | null) => (x == null ? '—' : fmt(100 * x, 2) + '%')
</script>

<template>
  <div class="table-wrap">
    <table>
      <thead>
        <tr>
          <th>方法</th>
          <th>点数</th>
          <th>MAE</th>
          <th>RMSE</th>
          <th>sMAPE</th>
          <th>WAPE</th>
          <th>季节 MASE</th>
          <th>平均偏差</th>
          <th>综合分</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="row.name">
          <td>{{ researchLabel(row.name) }}</td>
          <td>{{ row.count ?? '—' }}</td>
          <td>{{ fmt(row.mae ?? row.MAE) }}</td>
          <td>{{ fmt(row.rmse ?? row.RMSE) }}</td>
          <td>{{ percent(row.smape ?? row.sMAPE) }}</td>
          <td>{{ percent(row.wape ?? row.WAPE) }}</td>
          <td>{{ fmt(row.mase ?? row.MASE_seasonal) }}</td>
          <td>{{ fmt(row.bias ?? row.ME_Bias) }}</td>
          <td>{{ fmt(row.composite) }}</td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
