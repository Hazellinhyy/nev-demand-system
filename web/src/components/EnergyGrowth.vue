<script setup lang="ts">
import { computed } from 'vue'
import { ArrowUpRight } from '@lucide/vue'
import type { Comparison, MarketGrowth } from '../api/market'
import { monthLabel } from '../api/terms'
import { fmt, signed } from '../api/view'

const props = defineProps<{
  result: MarketGrowth
  matched: boolean
  view: 'chart' | 'table'
  canExtend: boolean
}>()
defineEmits<{ compare: [value: Comparison]; extend: [month: string]; sample: [matched: boolean] }>()

const mode = computed(() => (props.result.comparison === 'yoy' ? '同比' : '环比'))
const sample = computed(() => props.result.matched)
const data = computed(() => (props.matched ? sample.value?.breakdown : props.result))
const rows = computed(() => data.value?.items ?? [])
const scale = computed(
  () => Math.max(...rows.value.map((item) => Math.abs(item.contribution_pp ?? 0))) || 1,
)
const plugIn = computed(() => rows.value.find((item) => item.energy_type === '插电式混合动力'))
const otherDelta = computed(() => {
  const reference = props.matched ? props.result : sample.value?.breakdown
  return reference?.items.find((item) => item.energy_type === '插电式混合动力')?.delta
})
const partial = computed(() => rows.value.some((item) => item.delta == null))

function change(value: number | null, unit = '') {
  if (value == null) return '—'
  const digits = Math.abs(value) < 0.01 && value !== 0 ? 6 : 2
  return (value > 0 ? '+' : '') + fmt(value, digits) + unit
}
function share(value: number | null) {
  return value == null ? '—' : value > 0 && value < 0.01 ? '＜0.01%' : fmt(value, 2) + '%'
}
function direction(value: number | null) {
  return !value ? '' : value > 0 ? 'gain' : 'loss'
}
function movement(delta: number) {
  return delta ? (delta > 0 ? '增加 ' : '减少 ') + fmt(Math.abs(delta)) + ' 辆' : '持平'
}
</script>

<template>
  <section class="growth" id="energyGrowth" aria-labelledby="growthHeading">
    <header class="section-head">
      <h2 id="growthHeading">各动力类型对销量增速的贡献</h2>
      <div class="toolbar">
        <div class="segmented" role="group" aria-label="对比方式">
          <button
            type="button"
            :aria-pressed="result.comparison === 'yoy'"
            @click="$emit('compare', 'yoy')"
          >
            同比
          </button>
          <button
            type="button"
            :aria-pressed="result.comparison === 'mom'"
            @click="$emit('compare', 'mom')"
          >
            环比
          </button>
        </div>
        <div class="segmented" role="group" aria-label="车系范围">
          <button type="button" :aria-pressed="!matched" @click="$emit('sample', false)">
            全部样本
          </button>
          <button type="button" :aria-pressed="matched" @click="$emit('sample', true)">同车系</button>
        </div>
      </div>
    </header>

    <div v-if="result.sales == null || result.base_sales == null" class="notice" role="status">
      {{ monthLabel(result.month) }} 与 {{ monthLabel(result.base_month) }} 无法进行{{ mode }}比较。
      <template v-if="result.sales == null">所选止月没有销量记录。</template>
      <template v-else-if="canExtend">
        基期在筛选范围外。
        <button type="button" class="link" @click="$emit('extend', result.base_month)">
          将起月扩展至 {{ result.base_month }}
        </button>
      </template>
      <template v-else>当前范围缺少基期记录。</template>
    </div>
    <p v-else-if="matched && !sample?.count" class="notice" role="status">
      {{ result.base_month }} 与
      {{ result.month }} 没有身份明确、厂商和动力分类均一致的车系。请切换到全部样本。
    </p>
    <template v-else-if="data">
      <div class="summary" aria-live="polite">
        <div>
          <span>{{ monthLabel(data.month) }} · {{ matched ? '同车系' : '样本' }}销量</span>
          <strong>{{ fmt(data.sales) }} <small>辆</small></strong>
        </div>
        <div>
          <span>{{ monthLabel(data.base_month) }} · 基期</span>
          <strong>{{ fmt(data.base_sales) }} <small>辆</small></strong>
        </div>
        <div>
          <span>销量增减</span>
          <strong :class="direction(data.delta)">{{ change(data.delta) }} <small>辆</small></strong>
        </div>
        <div>
          <span>{{ mode }}增速</span>
          <strong :class="direction(data.growth_pct)">{{ change(data.growth_pct, '%') }}</strong>
        </div>
      </div>
      <p v-if="sample" class="note cohort">
        <b>同车系对照</b>
        <template v-if="sample.count">
          {{ fmt(sample.count) }} 个车系在两期均有记录且动力分类一致，{{ mode }}增速
          {{ signed(sample.breakdown.growth_pct) }}。
        </template>
        <template v-else>两期无可对照车系。</template>
        <template v-if="sample.changed_count"
          >另有
          {{ fmt(sample.changed_count) }} 个可匹配车系的动力分类发生变化，已从对照组剔除。</template
        >
        <template v-if="matched">全部样本同期增速为 {{ signed(result.growth_pct) }}。</template>
      </p>
      <p v-if="data.base_sales === 0" class="notice">基期样本销量为 0，无法计算增速和增长贡献。</p>
      <p v-else-if="partial" class="notice">
        部分动力类型只在一期有记录。缺测项不计作零，各项贡献无法完整加总。
      </p>
      <div v-if="view === 'chart'" class="bars" role="group" aria-label="各动力对样本增速的贡献">
        <div class="row labels">
          <span>动力类型</span>
          <span class="axis">负向贡献 ← 0 → 正向贡献</span>
          <span>贡献（百分点）</span>
          <span>增减（辆）</span>
          <span>份额变化（百分点）</span>
        </div>
        <div class="row entry" v-for="item in rows" :key="item.energy_type">
          <b>{{ item.energy_type }}</b>
          <div class="track" aria-hidden="true">
            <i
              v-if="item.contribution_pp"
              :class="direction(item.contribution_pp)"
              :style="{ width: (Math.abs(item.contribution_pp) / scale) * 50 + '%' }"
            ></i>
          </div>
          <strong :class="direction(item.contribution_pp)"
            ><small>贡献 </small>{{ change(item.contribution_pp) }}<small> 个百分点</small></strong
          >
          <span><small>销量 </small>{{ change(item.delta) }}<small> 辆</small></span>
          <span><small>份额 </small>{{ change(item.share_change_pp) }}<small> 个百分点</small></span>
        </div>
      </div>
      <div v-else class="table-wrap" tabindex="0" role="region" aria-label="动力销量与增长贡献明细">
        <table>
          <thead>
            <tr>
              <th>动力类型</th>
              <th class="num">基期（辆）</th>
              <th class="num">本期（辆）</th>
              <th class="num">增减（辆）</th>
              <th class="num">{{ mode }}增速</th>
              <th class="num">基期份额</th>
              <th class="num">本期份额</th>
              <th class="num">变化（百分点）</th>
              <th class="num">贡献（百分点）</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in rows" :key="item.energy_type">
              <th scope="row">{{ item.energy_type }}</th>
              <td class="num">{{ fmt(item.base_sales) }}</td>
              <td class="num">{{ fmt(item.sales) }}</td>
              <td class="num">{{ change(item.delta) }}</td>
              <td class="num">{{ change(item.growth_pct, '%') }}</td>
              <td class="num">{{ share(item.base_share_pct) }}</td>
              <td class="num">{{ share(item.share_pct) }}</td>
              <td class="num">{{ change(item.share_change_pp) }}</td>
              <td class="num" :class="direction(item.contribution_pp)">
                {{ change(item.contribution_pp) }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div
        v-if="plugIn && plugIn.delta != null && plugIn.share_change_pp != null && rows.length > 1"
        class="insight"
      >
        <b>插混观察</b>
        单列插混车系销量{{ mode }}{{ movement(plugIn.delta) }}，份额由
        {{ share(plugIn.base_share_pct) }} 变为 {{ share(plugIn.share_pct) }}（{{
          change(plugIn.share_change_pp)
        }}
        个百分点）。
        <template v-if="otherDelta != null && otherDelta !== plugIn.delta">
          按{{ matched ? '全部样本' : '同车系' }}计算，插混销量{{ movement(otherDelta) }}。
          <strong v-if="otherDelta * plugIn.delta < 0">两种口径的变化方向相反。</strong>
        </template>
        增程和多种动力车系单列，无法从车系总量推算各配置的销量。
      </div>
      <p class="note">
        增长贡献（百分点）＝ 该类销量增减 ÷ 基期样本总销量 × 100。份额变化比较各期在样本中的占比。
        “—”表示缺少观测或分母为零。
      </p>
    </template>
    <details>
      <summary>研究依据与适用范围</summary>
      <p>
        同车系对照只保留两期均有唯一记录、厂商和车系名称相同、动力分类未变且身份明确的样本。两期的份额与增速均按该组重新计算。此法会排除新入榜和退出的车系，不能据此推断购车意愿或因果关系。
      </p>
      <p>
        <a
          href="https://www.marketsandmarkets.com/ResearchInsight/electric-vehicle-growth.asp"
          target="_blank"
          rel="noopener noreferrer"
          >MarketsandMarkets 行业观察 <ArrowUpRight :size="13"
        /></a>
        关注插电式混合动力与充电条件。其
        <a
          href="https://www.marketsandmarkets.com/Market-Reports/electric-vehicle-market-209371461.html"
          target="_blank"
          rel="noopener noreferrer"
          >全球电动车报告 <ArrowUpRight :size="13"
        /></a>
        按美元估计市场规模，两页预测起年及终值不同。本页只使用当前版本的车系月榜，全球金额增速未用于车型销量预测。
      </p>
    </details>
  </section>
</template>

<style scoped>
.growth {
  display: grid;
  gap: 14px;
  grid-template-columns: minmax(0, 1fr);
  container-type: inline-size;
}
.summary {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
  padding: 15px 18px;
  border-radius: 10px;
  background: #f4f7fd;
}
.summary span,
.labels,
details p {
  font-size: 13px;
  color: var(--muted);
}
.summary strong {
  display: block;
  font-size: clamp(19px, 2vw, 26px);
  letter-spacing: -0.03em;
  line-height: 1.45;
}
.summary small {
  font-size: 13px;
  font-weight: 500;
}
.cohort b,
.insight b {
  color: var(--blue);
  margin-right: 8px;
}
.gain {
  color: var(--up);
}
.loss {
  color: var(--down);
}
.bars {
  display: grid;
}
.row {
  display: grid;
  grid-template-columns: minmax(136px, 1fr) minmax(180px, 2.3fr) 108px 102px 136px;
  align-items: center;
  gap: 14px;
  padding: 12px 6px;
  border-bottom: 1px solid var(--line-soft);
  text-align: right;
}
.row > :first-child {
  text-align: left;
}
.axis {
  text-align: center;
}
.track {
  position: relative;
  height: 12px;
  border-radius: 3px;
  background: #f2f5fa;
}
.track::before {
  content: '';
  position: absolute;
  left: 50%;
  top: -6px;
  height: 24px;
  border-left: 1px solid #8796ae;
}
.track i {
  position: absolute;
  height: 100%;
  background: currentColor;
  min-width: 1px;
}
.track .gain {
  left: 50%;
  border-radius: 0 3px 3px 0;
}
.track .loss {
  right: 50%;
  border-radius: 3px 0 0 3px;
}
.entry small {
  display: none;
}
.insight {
  padding: 10px 14px;
  background: #f3f7ff;
  border-left: 3px solid var(--blue);
  line-height: 1.8;
}
details p {
  margin-top: 8px;
}
.growth .table-wrap {
  margin: 0;
}
@container (max-width: 760px) {
  .summary {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px;
    padding: 12px;
  }
  .summary span {
    font-size: 12px;
  }
  .labels {
    display: none;
  }
  .entry {
    grid-template-columns: 1fr auto;
    text-align: left;
    font-size: 13px;
    gap: 6px;
    padding: 12px 0;
  }
  .track {
    grid-row: 2;
    grid-column: 1/-1;
    height: 9px;
    margin: 4px 0;
  }
  .entry small {
    display: inline;
    font-size: 12px;
    color: inherit;
  }
  .entry > span {
    color: var(--muted);
    font-size: 12px;
  }
  .entry > :last-child,
  .entry > strong {
    text-align: right;
  }
}
</style>
