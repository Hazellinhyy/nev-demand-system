<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { ChevronRight, CircleHelp, RefreshCw } from '@lucide/vue'
import { api } from '../api'
import { fmt, pct, useLoad } from '../api/view'
import { monthLabel, versionTitle } from '../api/terms'
import type { DataQuality } from '../api/market'
import { fieldCompleteness, type IssueKind } from '../api/quality'
import { useSession } from '../stores/session'
import Feedback from '../components/Feedback.vue'
import EnergyCoverage from '../components/EnergyCoverage.vue'
import EnergyReview from '../components/EnergyReview.vue'
import QualityIssues from '../components/QualityIssues.vue'
import QualityTrend from '../components/QualityTrend.vue'
import QualityUsability from '../components/QualityUsability.vue'
import QualityFields from '../components/QualityFields.vue'

defineOptions({ name: 'QualityView' })
const session = useSession()
const { data: q, loading, error, load } = useLoad<DataQuality>()
const coverage = computed(() => q.value?.coverage)
const fields = computed(() => q.value?.field_quality)
const issues = ref<InstanceType<typeof QualityIssues>>()
const expanded = ref(false)
const formulas = ref(false)
const changed = ref(false)
const scope = computed(() =>
  q.value?.sales_start && q.value?.sales_end
    ? monthLabel(q.value.sales_start) + ' — ' + monthLabel(q.value.sales_end)
    : '暂无数据',
)
const rate = (value: number | null) => (value == null ? '未评估' : pct(value))
const reconcile = computed(() => {
  if (!q.value) return false
  const { coverage: c, field_quality: f, version_diff: v, sales_rows: n, continuity: t } = q.value
  const ratioOk = (a: number, b: number, r: number | null) =>
    b === 0 ? r === null : r != null && Math.abs((100 * a) / b - r) <= 0.005001
  return (
    c.total_rows === n &&
    c.matched_rows === q.value.energy_matched_rows &&
    c.match_rate === q.value.energy_match_rate &&
    c.matched_rows + c.unmatched_rows + c.pending_rows + c.unknown_rows === n &&
    c.unclassified_rows === n - c.matched_rows &&
    c.nev_rows <= c.matched_rows &&
    ratioOk(c.matched_rows, n, c.match_rate) &&
    ratioOk(c.matched_sales, c.total_sales, c.weighted_rate) &&
    ratioOk(t.observed_months, t.expected_months, t.rate) &&
    f.nonempty_cells + f.missing_cells === n * 6 &&
    f.total_cells === n * 6 &&
    ratioOk(f.nonempty_cells, f.total_cells, f.completeness_rate) &&
    v.baseline_rows + v.added_rows - v.deleted_rows === v.extended_rows &&
    (
      [
        'total_rows',
        'matched_rows',
        'pending_rows',
        'unknown_rows',
        'unmatched_rows',
        'nev_rows',
        'total_sales',
        'matched_sales',
        'missing_cells',
        'total_cells',
      ] as const
    ).every((k) => c.monthly.reduce((s, m) => s + m[k], 0) === c[k])
  )
})

function refresh() {
  return load(async (signal) => {
    const summary = await api<DataQuality>('/api/data-quality', { signal })
    if (
      !summary?.provenance ||
      !summary.continuity ||
      !summary.usability ||
      !summary.field_quality?.missing_by_field ||
      !Array.isArray(summary.coverage?.monthly) ||
      !Array.isArray(summary.coverage.missing_months) ||
      !Array.isArray(summary.coverage.top_vehicles) ||
      !Array.isArray(summary.anomalies) ||
      !Array.isArray(summary.ingestion?.stages) ||
      !Array.isArray(summary.version_diff?.added_months)
    ) {
      throw new Error('数据质量信息不完整，请重启本机服务后重试或刷新页面。')
    }
    return summary
  })
}
function versionChanged() {
  changed.value = true
  void refresh()
}
function openRecords(kind?: IssueKind, month?: string) {
  issues.value?.open(kind, month)
}
async function showReasons() {
  expanded.value = true
  await nextTick()
  document.getElementById('showUnclassified')?.focus({ preventScroll: true })
  document.getElementById('coverageBreakdown')?.scrollIntoView({ block: 'center' })
}
void refresh()
</script>

<template>
  <div class="stack quality">
    <p v-if="changed && q" role="status" class="notice">
      数据版本已变化。已刷新汇总并重置筛选与分页，请重新核对。
    </p>
    <Feedback :error="error" :loading="loading" :on-retry="refresh" />
    <template v-if="q && coverage && fields">
      <section class="panel overview">
        <header class="section-head">
          <h2>数据质量概览</h2>
          <span class="range"
            >{{ versionTitle(q.provenance.active_version) }} · {{ scope }} · 全部能源</span
          >
          <div class="toolbar">
            <button
              class="link"
              :aria-expanded="formulas"
              aria-controls="qualityMethods"
              @click="formulas = !formulas"
            >
              <CircleHelp :size="15" />指标说明
            </button>
            <button title="刷新数据" aria-label="重新读取" class="icon" @click="refresh">
              <RefreshCw :size="15" />
            </button>
          </div>
        </header>
        <p v-if="!reconcile" class="error">部分统计未能核对，请重新读取后再分析。</p>
        <p v-if="q.last_update_failed" class="notice">
          最近一次更新未全部完成，当前展示{{ versionTitle(q.provenance.active_version) }}。
        </p>
        <div id="qualityGrid">
          <div>
            <span>有效销量记录数</span>
            <b>{{ fmt(q.sales_rows) }}</b> 条
            <small>其中新能源样本 {{ fmt(coverage.nev_rows) }} 条</small>
          </div>
          <div>
            <span>核心字段完整率 <small>清洗后</small></span>
            <b>{{ fieldCompleteness(fields) }}</b>
            <small
              >{{ fmt(fields.nonempty_cells) }} / {{ fmt(fields.total_cells) }} 格 · 缺失
              {{ fmt(fields.missing_cells) }} 格</small
            >
          </div>
          <div>
            <span>能源识别覆盖率</span>
            <b class="matched">{{ rate(coverage.match_rate) }}</b>
            <small>{{ fmt(coverage.matched_rows) }} / {{ fmt(q.sales_rows) }} 条</small>
          </div>
          <div>
            <span>销量加权能源覆盖率</span>
            <b>{{ rate(coverage.weighted_rate) }}</b>
            <small>{{ fmt(coverage.matched_sales) }} / {{ fmt(coverage.total_sales) }}&nbsp;辆</small>
          </div>
          <div>
            <span>时间序列连续性</span>
            <b>{{ rate(q.continuity.rate) }}</b>
            <small
              >有记录的月份 {{ fmt(q.continuity.observed_months) }} /
              {{ fmt(q.continuity.expected_months) }} 个月</small
            >
          </div>
          <div>
            <span>待核验记录数</span>
            <b :class="{ attention: coverage.unclassified_rows }">{{
              fmt(coverage.unclassified_rows)
            }}</b>
            条
            <button
              v-if="coverage.unclassified_rows"
              class="link reason"
              aria-controls="coverageBreakdown"
              @click="showReasons"
            >
              追溯能源未明确原因 <ChevronRight :size="13" />
            </button>
            <small v-else>{{ q.sales_rows ? '能源类型均已明确' : '暂无数据' }}</small>
          </div>
        </div>
        <dl id="qualityMethods" v-if="formulas" class="methods">
          <div>
            <dt>有效销量记录数</dt>
            <dd>统计清洗后保留的月度销量记录。每条表示一个月内某厂商、车系的销量，销量单位为辆。</dd>
          </div>
          <div>
            <dt>核心字段完整率</dt>
            <dd>
              六个字段中非空的单元格数 ÷
              有效记录总格数。原始数据与清洗后数据分别统计。百分比四舍五入，缺失格数按实际值显示。
            </dd>
          </div>
          <div>
            <dt>能源识别覆盖率</dt>
            <dd>
              能源类型明确的记录数 ÷
              全部有效记录数。该比例衡量分类依据的覆盖范围，不能用于估计分类准确率。
            </dd>
          </div>
          <div>
            <dt>销量加权能源覆盖率</dt>
            <dd>能源类型明确的记录销量合计 ÷ 全部有效记录销量合计。销量越高的记录，权重越大。</dd>
          </div>
          <div>
            <dt>时间序列连续性</dt>
            <dd>至少有一条销量记录的月份数 ÷ 首末观测月之间的全部月份数。单个车系仍可能缺月。</dd>
          </div>
          <div>
            <dt>待核验记录数</dt>
            <dd>未匹配、多种能源待核验和未知能源类别的记录数之和。其他数据异常单独统计。</dd>
          </div>
        </dl>
        <p class="conclusion" v-if="q.sales_rows">
          <strong>{{ fmt(q.usability.forecast_series) }} 个新能源车系</strong>满足当前预测条件。
          <template v-if="coverage.unclassified_rows"
            >能源未明确的
            {{ fmt(coverage.unclassified_rows) }} 条记录仍计入市场总量，不参与新能源预测。</template
          >
          <template v-else>所有有效记录均有能源依据，预测还需满足车系身份与连续月份要求。</template>
        </p>
        <p v-else class="muted">当前没有有效销量记录，暂时无法评估数据质量与预测条件。</p>
      </section>

      <div v-if="q.sales_rows" class="analytics">
        <QualityTrend :coverage="coverage" @records="openRecords" />
        <QualityUsability :stats="q.usability" :cutoff="q.sales_end" />
      </div>
      <EnergyCoverage
        v-if="q.sales_rows"
        :coverage="coverage"
        :anomalies="q.anomalies"
        :expanded="expanded"
        @expand="expanded = $event"
        @records="openRecords"
      />
      <EnergyReview
        v-if="q.sales_rows && session.analyst"
        :key="q.provenance.version_digest"
        :digest="q.provenance.version_digest"
        :months="coverage.monthly.map((m) => m.month)"
        @changed="versionChanged"
      />
      <QualityIssues
        v-if="session.analyst"
        ref="issues"
        :digest="q.provenance.version_digest"
        :months="coverage.monthly.map((m) => m.month)"
        @changed="versionChanged"
      />
      <QualityFields :quality="q" :scope="scope" @records="openRecords" />
    </template>
  </div>
</template>
<style scoped>
.quality {
  overflow-wrap: anywhere;
}
.overview {
  padding-block: 14px 0;
}
.overview .section-head {
  justify-content: flex-start;
  gap: 7px 16px;
}
.range {
  font-size: 12px;
  color: var(--muted);
}
.overview .toolbar {
  margin-left: auto;
}
#qualityGrid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  margin: 14px 0 17px;
  row-gap: 18px;
}
#qualityGrid > div {
  font-size: 13px;
  color: var(--muted);
  padding-inline: clamp(14px, 2vw, 34px) 8px;
  border-left: 1px solid var(--line);
}
#qualityGrid > div:nth-child(3n + 1) {
  padding-left: 0;
  border: 0;
}
#qualityGrid span {
  display: block;
  color: var(--ink);
  font-weight: 500;
}
#qualityGrid span small {
  background: #eef3f5;
  border-radius: 4px;
  padding: 2px 5px;
  font-size: 11px;
}
#qualityGrid div > small {
  display: block;
}
#qualityGrid b {
  font-size: clamp(24px, 2vw, 30px);
  letter-spacing: -0.035em;
  line-height: 1.48;
  color: var(--ink);
  font-weight: 650;
}
#qualityGrid b.matched,
.conclusion strong {
  color: var(--teal);
}
#qualityGrid b.attention {
  color: #ad6019;
}
.reason {
  display: flex;
  min-height: 19px;
  font-size: 12px;
  gap: 1px;
  justify-content: start;
  padding: 0;
  border: 0;
}
.conclusion {
  background: #f1f8f6;
  padding: 12px 17px;
  margin: 0 0 16px;
  font-size: 13px;
  color: #305a57;
  border-radius: 8px;
}
.overview > p.muted {
  padding-bottom: 16px;
}
.methods {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px 22px;
  margin: 18px 0;
  border-top: 1px solid var(--line);
  padding-top: 15px;
}
.methods dt {
  font-size: 13px;
  color: var(--ink);
  font-weight: 600;
}
.methods dd {
  font-size: 13px;
  color: var(--muted);
  font-weight: 400;
}
.analytics {
  display: grid;
  grid-template-columns: minmax(0, 1.48fr) minmax(360px, 1fr);
  gap: 18px;
}
.analytics:has(details[open]) {
  align-items: start;
}
@media (max-width: 1150px) {
  .analytics {
    grid-template-columns: 100%;
    gap: 14px;
  }
}
@media (max-width: 740px) {
  .overview .range {
    order: 1;
    flex-basis: 100%;
  }
  .overview .toolbar {
    gap: 4px;
  }
  .methods {
    grid-template-columns: 100%;
  }
  #qualityGrid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    row-gap: 15px;
  }
  #qualityGrid > div:nth-child(n) {
    padding: 0 8px;
    border-left: none;
  }
  #qualityGrid > div:nth-child(odd) {
    padding-left: 0;
  }
  #qualityGrid > div:nth-child(even) {
    border-left: 1px solid var(--line);
    padding-right: 0;
    padding-left: 12px;
  }
  #qualityGrid b {
    font-size: 22px;
  }
  #qualityGrid div > small {
    line-height: 1.5;
    font-size: 11px;
    text-wrap: balance;
  }
  .conclusion {
    padding: 10px 12px;
  }
}
</style>
