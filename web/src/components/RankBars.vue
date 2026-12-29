<script setup lang="ts">
import { computed } from 'vue'
import type { RankItem } from '../api/market'
import { fmt, marketShare } from '../api/view'

defineOptions({ name: 'RankBars' })
// 条长相对于本页最大销量绘制，份额以全部筛选结果为分母，数值始终取自接口，不在前端二次估算。
const props = withDefaults(
  defineProps<{ items: RankItem[]; unit?: string; selectable?: boolean; detail?: boolean }>(),
  {
    unit: '辆',
    selectable: false,
  },
)
const emit = defineEmits<{ select: [item: RankItem] }>()
const largest = computed(() => Math.max(1, ...props.items.map((item) => item.sales)))
</script>

<template>
  <div class="rank-bars">
    <component
      :is="selectable ? 'button' : 'div'"
      v-for="item in items"
      :key="item.rank ?? item.name"
      class="share-bar"
      :class="{ 'is-top': item.rank === 1, selectable }"
      :type="selectable ? 'button' : undefined"
      :title="
        detail
          ? '查看 ' + item.name + ' 的详情'
          : selectable
            ? '按 ' + item.name + ' 筛选'
            : fmt(item.sales) + ' ' + unit
      "
      @click="selectable && emit('select', item)"
    >
      <div class="rank-name">
        <span>{{ item.rank == null ? item.name : item.rank + '. ' + item.name }}</span>
        <span v-if="detail" class="variant">
          {{ item.maker }} · {{ item.energy_type }}
          <template v-if="item.ambiguous"> · 编号 {{ item.vehicle_id || '缺失' }}</template>
        </span>
      </div>
      <span class="track" aria-hidden="true"
        ><i :style="{ width: (100 * item.sales) / largest + '%' }"></i
      ></span>
      <b>{{ fmt(item.sales) }}</b>
      <small v-if="item.share != null">{{ marketShare(item.share, item.sales) }}</small>
    </component>
  </div>
</template>

<style scoped>
.rank-bars {
  display: grid;
  gap: 4px;
  container-type: inline-size;
}
.rank-bars .track {
  height: 7px;
  background: #edf2fb;
  border-radius: 6px;
}
.rank-bars .track i {
  background: #91aff6;
  border-radius: 6px;
}
.rank-bars .is-top .track i {
  background: var(--blue);
}
.rank-bars .share-bar:nth-child(2) .track i {
  background: #5b83ed;
}
.rank-bars .share-bar:nth-child(3) .track i {
  background: #779af3;
}

.rank-bars .share-bar {
  grid-template-columns: minmax(90px, 33%) minmax(36px, 1fr) auto auto;
  gap: 8px;
}
.rank-name {
  min-width: 0;
  white-space: normal;
  overflow-wrap: anywhere;
}
.variant {
  display: block;
  color: var(--muted);
  font-size: 12px;
}
.rank-bars b {
  text-align: right;
  min-width: 74px;
  font-weight: 610;
}
.rank-bars small {
  min-width: 52px;
  text-align: right;
}
button.selectable {
  justify-content: start;
  text-align: left;
  border-color: transparent;
  background: none;
  font-weight: 450;
  padding-inline: 6px;
}
button.selectable:not(:disabled):hover {
  text-decoration: none;
  background: var(--surface-2);
  border-color: transparent;
  color: var(--ink);
}
@container (max-width: 390px) {
  .rank-bars .share-bar {
    grid-template-columns: minmax(76px, 34%) minmax(24px, 1fr) auto auto;
    gap: 5px;
    font-size: 12px;
    padding-inline: 2px;
  }
  .rank-bars b {
    min-width: 59px;
  }
  .rank-bars small {
    min-width: 46px;
    font-size: 11px;
  }
}
</style>
