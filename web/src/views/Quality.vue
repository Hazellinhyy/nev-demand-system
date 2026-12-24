<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  Copy,
  RefreshCw,
  ListFilter,
  ChartPie,
  CircleHelp,
  TableProperties,
  CircleCheck,
} from '@lucide/vue'
import { dateTime, fmt, pct, useLoad } from '../api/view'
import { fieldLabels, type DataQuality } from '../api/market'
import type { IssueKind } from '../api/quality'
import { useSession } from '../stores/session'
import Feedback from '../components/Feedback.vue'
import EnergyCoverage from '../components/EnergyCoverage.vue'
import QualityIssues from '../components/QualityIssues.vue'

defineOptions({ name: 'QualityView' })
const session = useSession()
const { data: q, loading, error, load } = useLoad<DataQuality>()
const diff = computed(() => q.value?.version_diff)
const source = computed(() => q.value?.provenance)
const coverage = computed(() => q.value?.coverage)
const fields = computed(() => q.value?.field_quality)
const live = computed(() => q.value?.live_validation)
const issues = ref<InstanceType<typeof QualityIssues>>()
const expanded = ref(false)
const changed = ref(false)
const version = computed(() => (source.value?.active_version === 'extended' ? '自动更新版' : '清洗主表'))
const reconcile = computed(() => {
  if (!q.value) return false
  const { coverage: c, field_quality: f, version_diff: v, sales_rows: n } = q.value
  const months = c.monthly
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
      ] as const
    ).every((k) => months.reduce((s, m) => s + m[k], 0) === c[k])
  )
})
function refresh() {
  return load('/api/data-quality')
}
function versionChanged() {
  changed.value = true
  void refresh()
}
function openRecords(kind?: IssueKind, month?: string) {
  issues.value?.open(kind, month)
}
function historical(n?: number | null, unit = '条') {
  if (!q.value?.history.applicable) return '不适用'
  return n == null ? '依据不可用' : fmt(n) + ' ' + unit
}
async function copy() {
  if (!source.value) return
  try {
    await navigator.clipboard.writeText(source.value.version_digest)
    session.notify('已复制版本摘要', 'success')
  } catch {
    session.notify('浏览器未允许复制，请选中下方摘要手动复制', 'info')
  }
}
void refresh()
</script>
<template>
  <div class="stack quality">
    <p v-if="changed && q" role="status" class="notice">
      数据版本已变化。已刷新汇总并重置筛选与分页，请重新核对。
    </p>
    <Feedback :error="error" :loading="loading" :on-retry="refresh" />
    <template v-if="q && coverage && fields && source && diff && live">
      <section class="panel stack">
        <header class="section-head">
          <h2>
            {{ version }} · {{ q.sales_start ? q.sales_start + ' 至 ' + q.sales_end : '暂无样本' }} ·
            全部能源类型
          </h2>
          <div class="toolbar">
            <span v-if="!reconcile" class="tag bad">统计未对齐，请重新读取</span>
            <span v-else class="tag" :class="{ good: q.sales_rows }"
              ><CircleCheck v-if="q.sales_rows" :size="14" />{{
                q.sales_rows ? '分类与总数一致' : '暂无样本'
              }}</span
            >
            <button @click="refresh"><RefreshCw :size="14" />重新读取</button>
          </div>
        </header>
        <p class="lead" v-if="q.sales_rows">
          {{ fmt(q.sales_rows) }} 条销量记录中，{{
            fmt(coverage.matched_rows)
          }}
          条有明确能源依据，覆盖率为 <b>{{ pct(coverage.match_rate) }}</b>。其余
          {{ fmt(coverage.unclassified_rows) }} 条暂时无法明确分类。 已识别记录中有
          <b>{{ fmt(coverage.nev_rows) }} 条</b
          >属于新能源。未明确分类的记录保留在全量统计中，不纳入新能源筛选。
        </p>
        <small
          >销量截至 {{ q.sales_end || '暂无样本' }} · 最近成功更新
          {{ q.last_update_at ? dateTime(q.last_update_at) : '暂无可靠记录' }} · 本次读取
          {{ dateTime(q.read_at) }}（北京时间）</small
        >
        <p v-if="q.last_update_failed" class="notice">
          最近一次销量更新未完全成功。当前展示{{ version }}已发布的快照。
        </p>
      </section>
      <div class="kpis" id="qualityGrid">
        <div class="kpi">
          <small><ListFilter :size="15" />销量记录数 · 条</small><b>{{ fmt(q.sales_rows) }}</b>
          <span
            >{{ fmt(q.sales_months) }} 个观测月 · {{ fmt(q.sales_vehicles) }} 个车系 ·
            {{ fmt(q.sales_makers) }} 家厂商</span
          >
        </div>
        <div class="kpi hero">
          <small><ChartPie :size="15" />全版能源识别覆盖率</small
          ><b>{{ coverage.match_rate == null ? '暂无样本' : pct(coverage.match_rate) }}</b>
          <span>{{ fmt(coverage.matched_rows) }} / {{ fmt(q.sales_rows) }} 条</span>
        </div>
        <button
          class="kpi reveal"
          :aria-expanded="expanded"
          aria-controls="coverageBreakdown"
          @click="expanded = !expanded"
        >
          <small><CircleHelp :size="15" />尚不能明确分类 · 条</small
          ><b>{{ fmt(coverage.unclassified_rows) }}</b>
          <span>{{ expanded ? '收起' : '展开' }}原因与月份 {{ expanded ? '↑' : '↓' }}</span>
        </button>
        <div class="kpi">
          <small><TableProperties :size="15" />发布表六字段完整率</small
          ><b>{{ fields.completeness_rate == null ? '暂无样本' : pct(fields.completeness_rate) }}</b>
          <span
            >{{ fmt(fields.nonempty_cells) }} / {{ fmt(fields.total_cells) }} 格 · 缺失
            {{ fmt(fields.missing_cells) }} 格</span
          >
        </div>
      </div>
      <EnergyCoverage
        :coverage="coverage"
        :expanded="expanded"
        @expand="expanded = $event"
        @records="openRecords"
      />
      <QualityIssues
        v-if="session.analyst"
        ref="issues"
        :digest="source.version_digest"
        :months="coverage.monthly.map((m) => m.month)"
        @changed="versionChanged"
      />
      <section class="panel stack">
        <header class="section-head">
          <h2>发布表字段与观测月份</h2>
          <button v-if="session.analyst" @click="openRecords('missing')">核对缺失字段</button>
        </header>
        <p>
          六个字段共缺失 {{ fmt(fields.missing_cells) }} 格，涉及
          {{ fmt(fields.missing_rows) }} 条记录。另有
          {{ fmt(fields.placeholder_maker_rows) }} 条以“未知厂商”占位，按非空计入，仍缺少真实厂商依据。
        </p>
        <dl class="facts">
          <div v-for="(label, k) in fieldLabels" :key="k">
            <dt>{{ label }}缺失</dt>
            <dd>{{ fmt(fields.missing_by_field[k]) }} 格</dd>
          </div>
        </dl>
        <div class="toolbar">
          <b>同月多排名组 · {{ fmt(q.multi_rank_groups) }} 组</b>
          <button v-if="session.analyst" @click="openRecords('multi_rank')">展开组成员</button>
        </div>
        <p class="muted">
          同月、同厂商、同规范车系的多条记录可能对应不同编号，保留原行。 全版未观测月份{{
            coverage.missing_months.length
              ? '有 ' + coverage.missing_months.join('、')
              : q.sales_rows
                ? '为 0 个'
                : '暂无样本'
          }}。具体车系还可能单独缺月，缺月与观测到销量为 0 辆分开处理。
        </p>
        <ul v-if="q.warnings.length">
          <li v-for="w in q.warnings" :key="w">{{ w }}</li>
        </ul>
        <details>
          <summary>导入与清洗过程</summary>
          <div class="stack">
            <p class="muted">
              每个阶段单独核对。解析失败含缺失，同一条记录可有多个原因，剔除量只计一次。主表统计不含扩展月份。
            </p>
            <article v-for="stage in q.ingestion.stages" :key="stage.name">
              <h3>{{ stage.name }} · {{ stage.source }}</h3>
              <p>
                输入 {{ fmt(stage.input_rows) }} 条，剔除 {{ fmt(stage.dropped_rows) }} 条，输出
                {{ fmt(stage.output_rows) }} 条。厂商填充占位 {{ fmt(stage.maker_filled_rows) }} 条。
              </p>
              <p>
                无法解析或缺少月份 {{ fmt(stage.invalid_month_rows) }} 条、销量
                {{ fmt(stage.invalid_sales_rows) }} 条、车系 {{ fmt(stage.invalid_vehicle_rows) }} 条。
              </p>
              <small
                >阶段输入缺失格数 ·
                {{
                  Object.entries(fieldLabels)
                    .map(
                      ([key, label]) =>
                        label + ' ' + fmt(stage.missing_by_field[key as keyof typeof fieldLabels]),
                    )
                    .join(' · ')
                }}</small
              >
            </article>
            <p v-for="item in q.ingestion.unavailable" :key="item" class="notice">{{ item }}</p>
          </div>
        </details>
      </section>
      <section class="panel stack">
        <h2>当前库配置核验</h2>
        <p>{{ live.scope }} 本次读取 {{ dateTime(q.read_at) }}，与所选销量版本独立。</p>
        <dl class="facts" id="liveValidation">
          <div>
            <dt>当前库配置通过率</dt>
            <dd>
              {{ live.pass_rate == null ? '未评估' : pct(live.pass_rate) }} ·
              {{ fmt(live.active_spec_count) }} / {{ fmt(live.evaluated_spec_count) }} 款
            </dd>
          </div>
          <div>
            <dt>问题配置</dt>
            <dd>{{ fmt(live.issue_spec_count) }} 款</dd>
          </div>
          <div>
            <dt>隔离销量快照</dt>
            <dd>{{ fmt(live.isolated_sales_snapshots) }} 份</dd>
          </div>
          <div>
            <dt>隔离参数页</dt>
            <dd>{{ fmt(live.isolated_spec_pages) }} 页</dd>
          </div>
        </dl>
      </section>
      <section class="panel stack">
        <h2>版本差异 · 清洗主表 → 自动更新版</h2>
        <p>
          从 {{ diff.baseline_cutoff || '暂无样本' }} 的 {{ fmt(diff.baseline_rows) }} 条，到
          {{ diff.extended_cutoff || '暂无样本' }} 的 {{ fmt(diff.extended_rows) }} 条。新增
          {{ fmt(diff.added_rows) }} 条，删除 {{ fmt(diff.deleted_rows) }} 条，内容修订
          {{ fmt(diff.revised_rows) }} 行，仅排名变化 {{ fmt(diff.rank_changed_rows) }} 行。
        </p>
        <p>
          新增月份 {{ diff.added_months.join('、') || '无' }} · 自动更新版采用的增量配置
          {{ fmt(diff.approved_incremental_specs) }} 款。时间和配置覆盖均可能变化。
        </p>
      </section>
      <details class="panel" id="historyScope">
        <summary>历史核验 · {{ q.history.applicable ? '固定清单' : '不适用' }}</summary>
        <p>{{ diff.historical_scope }}</p>
        <dl class="facts">
          <div>
            <dt>2026 年 5 月差异核对 {{ historical(q.history.may_checked_rows) }}</dt>
            <dd>
              修订 {{ historical(diff.may_2026_reconciled_rows, '行') }} ·
              {{ historical(diff.may_2026_reconciled_cells, '格') }}
            </dd>
          </div>
          <div>
            <dt>历史多排名核验</dt>
            <dd>{{ historical(diff.history_53_groups_reconciled, '组') }}</dd>
          </div>
          <div>
            <dt>首批高值核验</dt>
            <dd>{{ historical(diff.high_45_outliers_reconciled) }}</dd>
          </div>
        </dl>
      </details>
      <details class="panel" id="sourceScope">
        <summary>来源与计算说明</summary>
        <div class="stack">
          <p>
            {{ version }} · 配置 {{ fmt(q.spec_rows) }} 款 · 已读
            {{ fmt(q.spec_columns_loaded) }} 个参数列 · 参数版本 {{ source.spec_revision || 'baseline' }}
          </p>
          <div>
            <button @click="copy"><Copy :size="14" />复制版本摘要</button><br /><code>{{
              source.version_digest
            }}</code>
          </div>
          <div>
            {{ source.sales_source_file }}<br /><code>{{ source.sales_source_sha256 }}</code>
          </div>
          <div>
            {{ source.specs_source_file }}<br /><code>{{ source.specs_source_sha256 }}</code>
          </div>
          <div class="table-wrap" v-if="q.metric_definitions?.length">
            <table>
              <thead>
                <tr>
                  <th>指标</th>
                  <th>字段来源</th>
                  <th>计算方法</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="m in q.metric_definitions" :key="m.metric">
                  <td class="wrap">{{ m.metric }}</td>
                  <td class="wrap">
                    <code>{{ m.field_source }}</code>
                  </td>
                  <td class="wrap">{{ m.formula }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </details>
    </template>
  </div>
</template>
<style scoped>
.quality .tag,
.quality .kpi small {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.quality .kpi b {
  font-size: clamp(22px, 2.1vw, 32px);
  letter-spacing: -0.035em;
}
.quality .kpi {
  gap: 6px;
}
.quality .reveal b {
  color: #a05a1d;
}
.quality > section:first-of-type {
  gap: 12px;
}
.quality {
  overflow-wrap: anywhere;
}
.lead {
  line-height: 1.85;
  font-size: 15px;
}
.lead b {
  color: var(--teal);
}
.reveal {
  text-align: left;
  align-items: flex-start;
  justify-content: flex-start;
  white-space: normal;
}
.reveal > span {
  color: var(--blue);
}
@media (min-width: 355px) and (max-width: 1140px) {
  .kpis {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
