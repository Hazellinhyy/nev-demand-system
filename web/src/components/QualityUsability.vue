<script setup lang="ts">
import { computed } from 'vue'
import type { QualityBlocks } from '../api/quality'
import { monthLabel } from '../api/terms'
import { fmt } from '../api/view'

const props = defineProps<{ stats: QualityBlocks['usability']; cutoff: string | null }>()

// 每一步保留的车系都属于上一步。模型比较允许截止月之前的样本，不并入预测漏斗。
const steps = computed(() => {
  const s = props.stats
  return [
    { label: '纳入统计', count: s.total_series, note: '全部能源类型' },
    {
      label: '有新能源样本',
      count: s.nev_series,
      note: fmt(s.total_series - s.nev_series) + ' 个无新能源记录',
    },
    { label: '车系身份明确', count: s.unique_series, note: fmt(s.ambiguous_series) + ' 个身份有歧义' },
    {
      label: '连续至少 8 个月',
      count: s.unique_series - s.short_series,
      note: fmt(s.short_series) + ' 个连续月份不足',
    },
    { label: '可预测', count: s.forecast_series, note: fmt(s.stale_series) + ' 个未覆盖截止月' },
  ]
})
</script>

<template>
  <section class="panel usability" id="usability">
    <header class="section-head">
      <h2>预测样本可用性</h2>
      <small>按车系名称统计 · 个</small>
    </header>
    <ol v-if="stats.total_series" aria-label="从全部车系筛选可预测样本">
      <li v-for="step in steps" :key="step.label">
        <span>{{ step.label }}</span>
        <b>{{ fmt(step.count) }}</b>
        <div class="track" aria-hidden="true">
          <i :style="{ width: (100 * step.count) / stats.total_series + '%' }"></i>
        </div>
        <small>{{ step.note }}</small>
      </li>
    </ol>
    <p v-else class="placeholder">暂无车系样本</p>
    <div class="comparison">
      <div>
        满足多模型比较条件 <b>{{ fmt(stats.compare_series) }} 个</b>
      </div>
      <small>其中 {{ fmt(stats.backtest_only_series) }} 个仅可回测</small>
    </div>
    <details>
      <summary>查看预测与模型比较条件</summary>
      <ul>
        <li>
          仅纳入已明确为新能源的销量记录。另有 {{ fmt(stats.unclassified_rows) }}
          条记录因能源类型未明确而排除。
        </li>
        <li>筛选新能源后，若同名车系对应多个厂商、不同编号或同月多条记录，无法唯一定位，不合并建模。</li>
        <li>预测使用最近一段连续销量，至少 8 个月并延续到 {{ monthLabel(cutoff) }}，不对缺月补零。</li>
        <li>
          模型比较独立筛选。最近连续样本至少 22 个月，按五分之一取整并保留 3 至 12 个月用于回测，训练至少
          18 个月。未覆盖截止月的车系只回测。
        </li>
      </ul>
      <p class="muted">以上仅判断样本条件，模型能否拟合及误差大小需通过实际实验评估。</p>
    </details>
  </section>
</template>

<style scoped>
.usability {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
ol {
  padding: 0;
  list-style: none;
}
ol li {
  display: grid;
  align-items: center;
  gap: 4px 10px;
  grid-template-columns: minmax(0, 1fr) auto;
  font-size: 13px;
}
ol li + li {
  margin-top: 13px;
}
ol b {
  text-align: right;
  font-size: 15px;
}
ol li:last-child span,
ol li:last-child b {
  font-weight: 650;
  color: var(--teal);
}
.track {
  height: 7px;
  border-radius: 2px;
  background: #e7efef;
}
.track i {
  display: block;
  height: 100%;
  background: #577f91;
  border-radius: inherit;
}
li:nth-child(2) i {
  background: #4e8d98;
}
li:nth-child(3) i {
  background: #3a938e;
}
li:nth-child(4) i {
  background: #21877d;
}
li:last-child i {
  background: var(--teal);
}
ol small {
  text-align: right;
  min-width: 120px;
}
.comparison {
  border-top: 1px solid var(--line);
  padding-top: 12px;
  font-size: 13px;
}
.comparison div {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
  justify-content: space-between;
  align-items: center;
}
.comparison b {
  font-size: 15px;
}
summary {
  color: var(--teal);
  font-size: 12px;
}
ul {
  color: var(--muted);
  font-size: 13px;
  margin-bottom: 8px;
}
</style>
