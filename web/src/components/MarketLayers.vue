<script setup lang="ts">
import { ArrowUpRight, CarFront, ChartNoAxesCombined, Factory, Zap } from '@lucide/vue'
import { computed } from 'vue'
import type { MarketOverview, RankItem } from '../api/market'
import { fmt, marketShare } from '../api/view'

const props = defineProps<{ data: MarketOverview }>()
defineEmits<{
  trend: []
  energy: [name: string]
  maker: [name: string]
  vehicle: [item: RankItem]
}>()

// 总览中的三组榜首都属于当前筛选，不受下方榜内搜索、排序和页码的影响。
const energy = computed(() => props.data.energy[0])
const maker = computed(() => props.data.top_makers[0])
const vehicle = computed(() => props.data.top_vehicles[0])
</script>

<template>
  <div id="marketLayers" class="layers" role="group" aria-label="当前筛选范围的累计销量与各维度销量首位">
    <button type="button" @click="$emit('trend')">
      <span><ChartNoAxesCombined />样本市场</span>
      <strong>{{ fmt(data.kpis.total_sales) }} 辆</strong>
      <small>{{ fmt(data.scope.months) }} 个月走势 <ArrowUpRight /></small>
    </button>
    <button type="button" v-if="energy" @click="$emit('energy', energy.energy_type)">
      <span><Zap />细分动力 · 首位</span>
      <strong :title="energy.energy_type">{{ energy.energy_type }}</strong>
      <small>{{ marketShare(energy.share, energy.sales) }} · 看厂商 <ArrowUpRight /></small>
    </button>
    <button type="button" v-if="maker" @click="$emit('maker', maker.name)">
      <span><Factory />车企 · 厂商首位</span>
      <strong :title="maker.name">{{ maker.name }}</strong>
      <small>{{ marketShare(maker.share, maker.sales) }} · 看车型 <ArrowUpRight /></small>
    </button>
    <button type="button" v-if="vehicle" @click="$emit('vehicle', vehicle)">
      <span><CarFront />车型 · 首位</span>
      <strong :title="[vehicle.name, vehicle.maker, vehicle.energy_type].join(' · ')">{{
        vehicle.name
      }}</strong>
      <small>{{ marketShare(vehicle.share, vehicle.sales) }} · 看详情 <ArrowUpRight /></small>
    </button>
  </div>
</template>

<style scoped>
.layers {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  margin: -6px -7px 14px;
  gap: 4px;
}
.layers button {
  display: grid;
  min-width: 0;
  grid-template-columns: minmax(0, 1fr);
  justify-items: start;
  text-align: left;
  gap: 3px;
  padding: 8px 12px;
  color: var(--ink);
  background: transparent;
  border: 0;
  border-radius: 10px;
}
.layers button:hover,
.layers button:focus-visible {
  background: #f1f5ff;
  color: var(--blue);
}
.layers span,
.layers small {
  display: flex;
  align-items: center;
  gap: 5px;
  color: var(--muted);
  font-size: 12px;
  font-weight: 500;
}
.layers svg {
  width: 15px;
  height: 15px;
  color: var(--blue);
}
.layers small {
  color: var(--blue);
  gap: 2px;
}
.layers small svg {
  width: 13px;
  height: 13px;
}
.layers strong {
  max-width: 100%;
  white-space: nowrap;
  font-size: clamp(15px, 1.4vw, 19px);
  font-weight: 650;
  overflow: hidden;
  text-overflow: ellipsis;
}
@media (max-width: 740px) {
  .layers {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    margin-bottom: 10px;
  }
  .layers button {
    padding: 6px;
  }
}
</style>
