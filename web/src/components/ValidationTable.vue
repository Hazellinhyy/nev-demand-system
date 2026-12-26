<script setup lang="ts">
import { computed } from 'vue'
import { holdoutMethods, type HoldoutScores } from '../api/validation'
import { fmt, pct } from '../api/view'

const props = defineProps<{ values: HoldoutScores; pooled?: boolean }>()
const rows = computed(() =>
  holdoutMethods.flatMap(([k, label]) => {
    const metrics = props.values[k]
    return metrics ? [{ label, ...metrics }] : []
  }),
)
const min = computed(() => Math.min(...rows.value.map((r) => r.mae)))
const max = computed(() => Math.max(1, ...rows.value.map((r) => r.mae)))
</script>
<template>
  <div class="table-wrap">
    <table>
      <thead>
        <tr>
          <th>方法</th>
          <th class="num">MAE（辆）</th>
          <th class="num">RMSE（辆）</th>
          <th class="num">MAPE</th>
          <th class="num">sMAPE</th>
          <th v-if="pooled" class="num">WAPE</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="r in rows" :key="r.label">
          <td>{{ r.label }}</td>
          <td class="num">
            <span class="magnitude" :class="{ chosen: r.mae === min }"
              ><i :style="{ width: (r.mae / max) * 100 + '%' }" /></span
            >{{ fmt(r.mae) }}
          </td>
          <td class="num">{{ fmt(r.rmse) }}</td>
          <td class="num">{{ pct(r.mape) }}</td>
          <td class="num">{{ pct(r.smape) }}</td>
          <td v-if="pooled" class="num">{{ pct(r.wape) }}</td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
<style scoped>
.magnitude {
  display: inline-block;
  vertical-align: middle;
  margin-right: 12px;
  width: clamp(48px, 7vw, 112px);
  background: var(--surface-2);
  text-align: left;
}
.magnitude i {
  display: block;
  height: 7px;
  background: #97adb5;
  border-radius: 2px;
}
@media (max-width: 540px) {
  .magnitude {
    display: block;
    width: 100%;
    margin: 0 0 4px;
  }
}
.chosen i {
  background: var(--teal);
}
</style>
