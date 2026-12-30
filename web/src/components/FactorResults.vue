<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowUpRight } from '@lucide/vue'
import { factorNames, reference, type FactorStudy } from '../api/factors'
import { fmt, pct } from '../api/view'

const props = defineProps<{ study: FactorStudy; folds: number }>()
const focus = ref(props.study.results[0]?.key)
const joint = computed(() => props.study.results.find((row) => row.key === 'combined'))
const shared = ref(Boolean(joint.value?.score))
const rows = computed(() => {
  const group = joint.value
  if (!shared.value || !group?.score) return props.study.results
  const origins = new Set(group.windows.filter((w) => w.prediction.length).map((w) => w.origin))
  return props.study.results.map((r) => ({
    ...r,
    score: r.common_score,
    points: group.points,
    folds: group.folds,
    windows: r.windows.filter((w) => origins.has(w.origin)),
  }))
})
const selected = computed(() => rows.value.find((row) => row.key === focus.value))
const score = computed(() => selected.value?.score)
const cohort = computed(() => props.study.cohort)
const maximum = computed(() => Math.max(1, ...rows.value.map((r) => Math.abs(r.score?.mae_saved ?? 0))))
function delta(value: number | null | undefined) {
  return value == null ? '—' : (value > 0 ? '+' : '') + fmt(value, 1)
}
function effect(value: number) {
  return value === 0 ? '持平' : (value > 0 ? '减少 ' : '增加 ') + fmt(Math.abs(value), 1) + ' 辆'
}
const unavailable = computed(() => {
  const row = selected.value
  if (!row) return ''
  const problem = props.study.issues[row.key] || row.windows.filter((w) => w.reason).at(-1)?.reason
  return (problem || '可用窗口不足两次').replace(/。$/, '') + '。'
})
function fields(row: Record<string, number>) {
  const labels: Record<string, string> = {
    tax_relief_rate: '购置税减免比例',
    tax_cut_next_month: '次月收紧标记',
    scrap_cap_yuan: '报废换购上限（元）',
    charging: '公共充电枪环比（%）',
    price: '汽车制造业出厂价格环比（%）',
    attention: '汽车消费指数',
  }
  return Object.entries(row)
    .map(([k, v]) => (labels[k] ?? k) + ' ' + fmt(v))
    .join(' · ')
}
const sources = computed(() => {
  const key = selected.value?.key
  if (key === 'policy') return []
  return (['charging', 'price', 'attention'] as const).filter((k) => k === key || key === 'combined')
})
</script>

<template>
  <section id="factorStudy" class="factor-study" aria-labelledby="factorTitle">
    <header class="section-head">
      <h3 id="factorTitle">加入外部因素，预测误差会降低吗？</h3>
      <div v-if="joint?.score" class="segmented" role="group" aria-label="外部因素检验窗口">
        <button type="button" :aria-pressed="!shared" @click="shared = false">各自可用窗口</button>
        <button type="button" :aria-pressed="shared" @click="shared = true">四项共同窗口</button>
      </div>
    </header>
    <p v-if="study.reason" class="notice">{{ study.reason }}</p>
    <template v-else-if="selected">
      <p class="note">
        基准包含本车销量、日历与同行市场。正值表示每月平均少错多少辆，负值表示误差增加。
        {{ shared ? '各行使用完全相同的月份。' : '每行只比较相同月份，不同行的月份可能不同。' }}
      </p>
      <div class="factor-grid" role="group" aria-label="选择因素查看回测证据">
        <div class="metrics heads" aria-hidden="true">
          <span>外部因素</span><span>可用窗口</span><span>基准 MAE</span><span>加入后 MAE</span
          ><span class="axis">误差增加 ← 0 → 误差降低</span><span>降低（辆）</span>
        </div>
        <button
          type="button"
          v-for="row in rows"
          :key="row.key"
          :data-factor="row.key"
          class="metrics"
          :aria-pressed="row.key === selected.key"
          @click="focus = row.key"
        >
          <b>{{ factorNames[row.key] }}</b>
          <span>{{ row.folds }} / {{ folds }}<small> 窗</small></span>
          <template v-if="row.score">
            <span><small>基准 </small>{{ fmt(row.score.baseline.mae, 1) }}</span>
            <span><small>加入后 </small>{{ fmt(row.score.augmented.mae, 1) }}</span>
            <span class="bar" aria-hidden="true">
              <i
                :class="{ loss: row.score.mae_saved < 0 }"
                :style="{ width: (Math.abs(row.score.mae_saved) / maximum) * 50 + '%' }"
              ></i>
            </span>
            <strong :class="row.score.mae_saved < 0 ? 'negative' : 'positive'"
              >{{ delta(row.score.mae_saved) }}<small> 辆</small></strong
            >
          </template>
          <span v-else class="missing">有效窗口不足两次</span>
        </button>
      </div>

      <section class="readout" aria-live="polite">
        <h4>{{ factorNames[selected.key] }} · {{ selected.points }} 个配对检验月</h4>
        <p v-if="score">
          与市场回归相比，月均绝对误差{{ effect(score.mae_saved) }}，{{ selected.folds }} 个窗口中有
          {{ score.wins }} 个误差降低。与同期近三月均值法相比，误差{{
            effect(score.average.mae - score.augmented.mae)
          }}。
        </p>
        <p v-else>{{ unavailable }}可尝试更短的预测周期或核对数据来源。</p>
        <p v-if="score" class="detail">
          近三月均值法 MAE {{ fmt(score.average.mae, 1) }} 辆 · 市场回归加入因素前后 WAPE
          {{ pct(score.baseline.wape) }} → {{ pct(score.augmented.wape) }} · RMSE
          {{ fmt(score.baseline.rmse, 1) }} → {{ fmt(score.augmented.rmse, 1) }} 辆
        </p>
        <p>{{ study.definitions[selected.key] }}</p>
        <p v-if="score && selected.folds === 2" class="detail">
          仅有两个回测窗口，结果容易受个别月份影响。
        </p>
        <template v-if="selected.key === 'combined'">
          <p>{{ study.definitions.policy }}</p>
          <p v-for="key in sources" :key="key">{{ study.definitions[key] }}</p>
        </template>
      </section>
      <details v-if="cohort" id="factorCohort">
        <summary>同周期的 {{ cohort.vehicles }} 个新能源车系，结果一致吗？</summary>
        <p>
          四项共同窗口覆盖 {{ cohort.points }} 个车系月。预测起点为 {{ cohort.origins.join('、') }}。
          按实际销量加权，WAPE 越低越好。
        </p>
        <div class="table-wrap" role="region" aria-label="新能源车系共同窗口回测" tabindex="0">
          <table>
            <thead>
              <tr>
                <th>方法</th>
                <th class="num">WAPE</th>
                <th class="num">比市场回归更准的车系</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <th scope="row">近三月均值</th>
                <td class="num">{{ pct(cohort.average) }}</td>
                <td class="num">参照</td>
              </tr>
              <tr>
                <th scope="row">市场回归</th>
                <td class="num">{{ pct(cohort.baseline) }}</td>
                <td class="num">基准</td>
              </tr>
              <tr v-for="row in cohort.rows" :key="row.key">
                <th scope="row">市场回归 + {{ factorNames[row.key] }}</th>
                <td class="num">{{ pct(row.wape) }}</td>
                <td class="num">{{ row.wins }} / {{ cohort.vehicles }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p>
          只统计截止月仍在榜、身份明确且历史足够的车系。按单车 MAE
          判断改善。多个车系可能同时受到相同事件影响，不能将车系月数当成独立实验次数。
        </p>
      </details>
      <details id="factorEvidence">
        <summary>核对每个窗口的可用数据、预测与实绩</summary>
        <p class="note">逐步列出实际参与拟合的变量。缺数或未满足训练条件的窗口不参与任何一侧的评分。</p>
        <div class="table-wrap" role="region" aria-label="外部因素逐月预测明细" tabindex="0">
          <table>
            <thead>
              <tr>
                <th>起点</th>
                <th>检验月</th>
                <th class="num">实绩</th>
                <th class="num">基准</th>
                <th class="num">加入后</th>
                <th>起点可见输入 / 跳过原因</th>
              </tr>
            </thead>
            <tbody>
              <template v-for="w in selected.windows" :key="w.origin">
                <tr v-if="w.reason">
                  <td>{{ w.origin }}</td>
                  <td colspan="5">{{ w.reason }}</td>
                </tr>
                <tr v-for="(v, i) in w.prediction" :key="w.months[i]">
                  <td>{{ w.origin }}</td>
                  <td>{{ w.months[i] }}</td>
                  <td class="num">{{ fmt(w.actual[i]) }}</td>
                  <td class="num">{{ fmt(w.baseline[i], 1) }}</td>
                  <td class="num">{{ fmt(v, 1) }}</td>
                  <td class="features">{{ fields(w.features[i]) }}</td>
                </tr>
              </template>
            </tbody>
          </table>
        </div>
        <p v-if="selected.current.reason" class="note">本期无法外推。{{ selected.current.reason }}。</p>
        <template v-else>
          <h4>本期试验外推 · 辆</h4>
          <p class="note">截至 {{ selected.current.origin }}。仅作研究，不计入检验分数或正式预测。</p>
          <dl class="facts">
            <div v-for="(month, i) in selected.current.months" :key="month">
              <dt>{{ month }}</dt>
              <dd>{{ fmt(selected.current.prediction[i], 0) }}</dd>
            </div>
          </dl>
        </template>
      </details>
      <details id="factorSources">
        <summary>来源、可用日期与检验规则</summary>
        <p>{{ study.protocol }}</p>
        <p>
          月报优先取当时可见的最新统计月，最多滞后两个月。历史月榜按当前版本回顾，无法还原所有修订，误差变化也可能来自共同的季节或趋势。
        </p>
        <div
          v-for="key in sources"
          :key="key"
          class="table-wrap"
          role="region"
          :aria-label="factorNames[key] + '来源'"
          tabindex="0"
        >
          <table>
            <caption>
              {{
                factorNames[key]
              }}
              ·
              {{
                study.definitions[key]
              }}
            </caption>
            <thead>
              <tr>
                <th>起点</th>
                <th>统计月</th>
                <th>可用日</th>
                <th class="num">指标值</th>
                <th>来源</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, origin) in study.at_origin" :key="origin">
                <td>{{ origin }}</td>
                <template v-if="row[key]">
                  <td>{{ row[key].month }}</td>
                  <td>{{ row[key].available }}</td>
                  <td class="num">{{ fmt(row[key].value) }}</td>
                  <td>
                    <a :href="reference(row[key].url)" rel="noopener noreferrer" target="_blank"
                      >原文 <ArrowUpRight :size="13"
                    /></a>
                  </td>
                </template>
                <td v-else colspan="4">没有可用记录</td>
              </tr>
            </tbody>
          </table>
        </div>
        <template v-if="['policy', 'combined'].includes(selected.key)">
          <p>
            以预测起点月末为界，选择目标月适用的最近已公布档位。报废换购按上限记录，部分月份生效的政策取月末状态。未公告的续期不视为取消。收紧标记为
            1 表示下月减免比例或上限降低，或开始限额。
          </p>
          <ul>
            <li v-for="event in study.events" :key="event.code + event.start">
              {{ event.published }} 发布 ·
              <a :href="reference(event.url)" target="_blank" rel="noopener noreferrer"
                >{{ event.code }} <ArrowUpRight :size="12"
              /></a>
              <br />{{ event.start }} 至 {{ event.end }} · {{ event.scope }}
            </li>
          </ul>
        </template>
      </details>
    </template>
  </section>
</template>

<style scoped>
.factor-study {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 10px;
  container-type: inline-size;
  border-bottom: 1px solid var(--line);
  padding-bottom: 16px;
}
.metrics {
  display: grid;
  align-items: center;
  grid-template-columns: 1.2fr 0.85fr 1fr 1fr 2fr 1fr;
  width: 100%;
  padding: 10px;
  gap: 8px;
  text-align: right;
  font-weight: 450;
  color: var(--ink);
  border: 1px solid transparent;
  border-bottom-color: var(--line-soft);
  border-radius: 0;
  box-shadow: none;
  font-size: 13px;
  background: none;
}
.metrics > :first-child {
  text-align: left;
}
.metrics[aria-pressed='true'] {
  background: #f1f5ff;
  border-color: #b9cdf8;
  border-radius: 9px;
}
.metrics[aria-pressed='true'] b {
  color: var(--blue);
}
.metrics small {
  display: none;
}
.heads,
.missing {
  font-size: 12px;
  color: var(--muted);
}
.missing {
  grid-column: 3/-1;
  text-align: center;
}
.bar {
  height: 10px;
  position: relative;
  background: #e9eef5;
  border-radius: 4px;
}
.bar::after {
  content: '';
  position: absolute;
  left: 50%;
  top: -3px;
  height: 16px;
  border-left: 1px solid #92a2b9;
}
.bar i {
  position: absolute;
  left: 50%;
  height: 100%;
  background: var(--up);
  border-radius: 0 3px 3px 0;
}
.bar .loss {
  left: auto;
  right: 50%;
  background: var(--down);
  border-radius: 3px 0 0 3px;
}
.axis {
  text-align: center;
}
.negative {
  color: var(--down);
}
.positive {
  color: var(--up);
}
.readout {
  background: #f5f8fc;
  padding: 12px 16px;
  border-radius: 10px;
}
h4 {
  font-size: 14px;
  margin: 0;
}
p,
li {
  margin: 4px 0;
  font-size: 13px;
}
.detail,
li,
details p {
  color: var(--muted);
}
ul {
  padding-left: 20px;
}
li {
  margin-top: 8px;
}
.features {
  white-space: normal;
  min-width: 160px;
}
caption {
  text-align: left;
  padding-bottom: 6px;
  font-size: 13px;
  color: var(--muted);
}
.facts > div {
  flex-basis: 120px;
  padding: 10px;
}
@container (max-width:720px) {
  .heads,
  .bar {
    display: none;
  }
  .metrics:not(.heads) {
    grid-template-columns: 1fr 1fr auto;
    padding: 9px 6px;
    gap: 5px;
  }
  .metrics b {
    grid-column: span 2;
  }
  .metrics small {
    display: inline;
    font-size: 11px;
  }
  .metrics > :nth-child(3) {
    text-align: left;
  }
  .missing {
    grid-column: 1/-1;
  }
}
</style>
