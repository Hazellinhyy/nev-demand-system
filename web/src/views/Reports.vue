<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { BookOpen, Download, FileStack, RotateCcw } from '@lucide/vue'
import { download, patch, post } from '../api'
import { useReportList } from '../composables/useReportList'
import { dateTime, fmt, pct, useAction, useLoad } from '../api/view'
import { predictionSeries, type Prediction } from '../api/prediction'
import { researchLabel } from '../api/research'
import { versionTitle } from '../api/terms'
import { useSession } from '../stores/session'
import ReportFilterPanel from '../components/ReportFilterPanel.vue'
import Feedback from '../components/Feedback.vue'
import ForecastOutcomes from '../components/ForecastOutcomes.vue'
import InventoryPlan from '../components/InventoryPlan.vue'
import Modal from '../components/Modal.vue'
import LineChart from '../components/LineChart.vue'

defineOptions({ name: 'ReportsView' })

const types = { single: '单车预测', compare: '销量对比', rolling: '滚动回测', battery: '电池需求' }
type Kind = keyof typeof types
type Row = Record<string, unknown>
interface Algorithm {
  name: string
  kind: Kind
  family: string
  implementation: string
  parameters: Row
  available: boolean
  dependencies: string[]
  reason: string
  min_train_months: number
  libraries: Record<string, string>
}
interface Config {
  executed_at?: string
  executed_by?: string
  version_key?: string
  as_of?: string
  train_start?: string
  train_end?: string
  test_start?: string
  test_end?: string
  parameters?: Row
  libraries?: Row
  added_months?: string[]
  source_digest?: string
  version_digest?: string
  base_file_digest?: string
  specs_file_digest?: string
  input_digest?: string
  stale?: boolean
  mode?: string
}
interface RecordItem {
  id: number
  title: string
  kind: Kind
  config: Config
  status: 'private' | 'published'
  username: string
  created_at: string
  parent_id?: number
  can_open_parent?: boolean
  vehicle: string
  summary_only: boolean
  can_rerun: boolean
  integrity_error?: boolean
  data_version?: string
  spec_revision?: string
  energy_type?: string
  algorithm: string
  horizon: number
  metrics: Row
}
interface Comparison {
  protocol: string
  results: Row[]
  best_by_rmse?: string
  observations: Row[]
  history_values: number[]
  history_labels: string[]
  forecast_labels: string[]
  test_months: number
}
interface Research {
  protocol: string
  series: Row[]
  scores: Row[]
  details: Row[]
  checks?: Row[]
  events?: Row[]
  vehicles?: Row[]
  later?: Row[]
  reference?: Row[]
  inputs?: { book?: { name: string; sha256: string }; supplement_hash?: string; release_id?: number }
}
interface SingleReport extends Prediction {
  created_at: string
  source_note: string
  selection_note: string
  conclusion: string
}
interface Detail extends RecordItem {
  result: { comparison?: Comparison; research?: Research; single?: SingleReport }
}

const session = useSession()
const route = useRoute()
const router = useRouter()
const base = '/api/forecast-runs'
const catalog = ref(false)
const {
  filters,
  appliedCount,
  versions,
  changed,
  index,
  page,
  pages,
  loading,
  error,
  loadPage,
  search,
  resetFilters,
} = useReportList<RecordItem>(base)
const {
  data: algorithms,
  load: getAlgorithms,
  loading: reading,
  error: directoryError,
} = useLoad<{ items: Algorithm[] }>()
const { data: selected, load: read, loading: opening, error: failed, reset: clear } = useLoad<Detail>()
const { perform, busy, problem } = useAction()
const reportId = computed(() => (route.query.id == null ? '' : String(route.query.id)))
const unit = (item: RecordItem) => (item.kind === 'battery' ? 'GWh' : '辆')
const range = (start?: string, end?: string) => (start && end ? start + ' 至 ' + end : '未记录')
const scope = computed(() => (session.admin ? '全部实验' : session.analyst ? '我的实验' : '已发布实验'))
const version = (r: RecordItem) => versionTitle(r.config.version_key || '')
const resultsHeading = ref<HTMLElement>()
async function turnPage(n: number) {
  await loadPage(n)
  if (!resultsHeading.value || loading.value || reportId.value) return
  await nextTick()
  resultsHeading.value?.focus({ preventScroll: true })
  if (window.matchMedia('(max-width: 829px)').matches)
    resultsHeading.value?.scrollIntoView({ block: 'start' })
}
const refreshAlgorithms = () => getAlgorithms('/api/algorithms')
function readDetail() {
  clear()
  problem.value = ''
  if (!reportId.value) return
  if (!/^[1-9]\d{0,14}$/.test(reportId.value)) {
    failed.value = '实验编号不正确'
    return
  }
  void read(base + '/' + reportId.value)
}
onMounted(() => {
  void loadPage()
  void refreshAlgorithms()
  readDetail()
})
watch(reportId, readDetail)
const open = (id?: number) => router.replace({ path: '/reports', query: id ? { id } : {} })

function saveFile(item: RecordItem, format: 'xlsx' | 'md' | 'pdf') {
  const name = format === 'xlsx' ? 'export.xlsx' : 'report.' + format
  void perform((signal) =>
    download(base + '/' + item.id + '/' + name, 'nev_run_' + item.id + '.' + format, signal),
  )
}
function publish(item: RecordItem) {
  const published = item.status !== 'published'
  const prompt = published
    ? '发布后，普通用户可以查看并下载报告正文与实验结果。'
    : '撤回后，普通用户将无法再访问该报告。'
  if (!window.confirm('实验 #' + item.id + ' · ' + prompt + '确认继续？')) return
  void perform(async (signal) => {
    const updated = await patch<Pick<RecordItem, 'id' | 'status'>>(
      '/api/admin/forecast-runs/' + item.id + '/publish',
      { published },
    )
    if (signal.aborted) return
    if (updated.id !== item.id || updated.status !== (published ? 'published' : 'private'))
      throw new Error('未能确认报告发布状态，请刷新列表后核对。')
    // 发布只变更可见性。保留原快照及本次打开的试算，换报告或换身份时仍由页面销毁。
    if (selected.value?.id === updated.id) selected.value = { ...selected.value, status: updated.status }
    session.notify(published ? '报告已发布' : '报告已撤回', 'success')
    await loadPage()
  })
}
function rerun(item: RecordItem) {
  void perform(async (signal) => {
    const { id } = await post<{ id: number }>(base + '/' + item.id + '/rerun')
    if (signal.aborted) return
    if (!Number.isSafeInteger(id) || id <= 0 || id === item.id)
      throw new Error('未收到有效的新实验编号，请到报告中心核对重跑记录。')
    if (selected.value?.id === item.id) await open(id)
    await loadPage()
    if (signal.aborted) return
    session.notify('重跑完成，已创建私有实验 #' + id, 'success')
  })
}

const compare = computed(
  () => (!selected.value?.summary_only && selected.value?.result.comparison) || undefined,
)
const research = computed(
  () => (!selected.value?.summary_only && selected.value?.result.research) || undefined,
)
const single = computed(
  () => (!selected.value?.summary_only && selected.value?.result.single) || undefined,
)
const singleChart = computed(() => single.value && predictionSeries(single.value))
const validationRange = computed(() => {
  const s = single.value
  if (!s?.metrics?.test_months) return '暂无留出验证'
  return range(s.history_labels.at(-s.metrics.test_months), s.history_labels.at(-1))
})
const number = (value: unknown) => (typeof value === 'number' && Number.isFinite(value) ? value : null)
function text(value: unknown): string {
  if (value == null || value === '') return '—'
  if (Array.isArray(value)) return value.map(text).join('、')
  if (typeof value === 'object')
    return Object.entries(value)
      .map(([k, v]) => k + ' = ' + text(v))
      .join(' · ')
  if (typeof value === 'boolean') return value ? '是' : '否'
  return typeof value === 'number' ? fmt(value, 5) : String(value)
}
function display(row: Row, key: string) {
  const n = number(row[key])
  if (key === 'horizon' && n === 0) return '全部'
  if (key === 'future') return row.future ? '样本外' : '样本内'
  if (n != null && ['smape', 'wape', 'mape', 'sMAPE', 'WAPE'].includes(key))
    return pct(n * (research.value ? 100 : 1))
  if (key === 'status' && String(row[key]).startsWith('不可用：')) return '模型暂不可用'
  return researchLabel(text(row[key]))
}
const labels: Record<string, string> = {
  algorithm: '算法',
  status: '运行状态',
  name: '模型',
  horizon: '窗口（月）',
  step: '步序',
  count: '计分数',
  mae: 'MAE',
  rmse: 'RMSE',
  mape: 'MAPE',
  smape: 'sMAPE',
  wape: 'WAPE',
  mase: '季节 MASE',
  bias: 'ME 偏差',
  composite: '综合分',
  origin: '预测起点',
  month: '月份',
  actual: '实绩',
  scale: '季节尺度',
  future: '样本区间',
  stage_one: '销量回归',
  stage_two: '特征修正',
  teacher_one: '对照销量预测',
  teacher_two: '对照修正预测',
  forecast: '全国预测',
  passenger_gwh: '乘用车折算',
  basis: '容量基准月',
  source: '来源状态',
  vehicle: '车系',
  low: '下限 GWh',
  high: '上限 GWh',
  sales: '销量（辆）',
  observed: '后续实绩',
  available: '可用月',
  kind: '类型',
  value: '数值',
  unit: '单位',
  url: '来源链接',
  teacher: '样本销量',
  project: '市场销量',
  external: '外部销量',
  reconstructed: '累计复算',
  year_total: '年内累计',
  published: '发布日期',
  row: '记录行',
  MASE_seasonal: '季节 MASE',
  ME_Bias: 'ME 偏差',
}
const chart = computed(() => {
  const r = research.value
  const c = compare.value
  if (r?.series?.length) {
    const keys =
      selected.value?.kind === 'battery'
        ? ['actual', 'forecast']
        : ['actual', 'teacher_two', 'stage_two']
    return {
      labels: r.series.map((row) => String(row.month)),
      series: keys.map((key, i) => ({
        name: labels[key],
        dash: i === 1,
        values: r.series.map((row) => number(row[key])),
      })),
    }
  }
  if (!c) return
  const winner = c.results.find((row) => row.algorithm === c.best_by_rmse)
  const history = c.history_values
  const months = [...c.history_labels, ...c.forecast_labels]
  const series: { name: string; values: (number | null)[]; dash?: boolean }[] = [
    { name: '实绩', values: history },
  ]
  if (winner && Array.isArray(winner.validation_forecast) && Array.isArray(winner.forecast)) {
    series.push({
      name: c.best_by_rmse + ' · 回测',
      values: [...Array(history.length - c.test_months).fill(null), ...winner.validation_forecast],
    })
    if (winner.forecast.length)
      series.push({
        name: '样本外推',
        values: [...Array(history.length).fill(null), ...winner.forecast],
        dash: true,
      })
  }
  return { labels: months, series }
})
const tables = computed(() => {
  const c = compare.value
  const r = research.value
  const sections: { name: string; rows: Row[]; keys: string[] }[] = []
  const add = (name: string, rows?: Row[], keys?: string[]) => {
    if (rows?.length)
      sections.push({ name, rows, keys: keys || [...new Set(rows.flatMap((row) => Object.keys(row)))] })
  }
  if (c) {
    add('同一测试区间的算法结果', c.results, ['algorithm', 'status', 'mae', 'rmse', 'mape', 'smape'])
    const labels = [...c.history_labels.slice(-c.test_months), ...c.forecast_labels]
    const values = c.history_values.slice(-c.test_months)
    const paths = c.results.map((row) => [
      ...(Array.isArray(row.validation_forecast_raw) && row.validation_forecast_raw.length
        ? row.validation_forecast_raw
        : (row.validation_forecast as number[])),
      ...(Array.isArray(row.forecast_raw) && row.forecast_raw.length
        ? row.forecast_raw
        : (row.forecast as number[])),
    ])
    add(
      '测试期与外推期逐月结果（辆）',
      labels.map((month, i) => ({
        month,
        区间: i < c.test_months ? '测试期' : '外推期',
        actual: values[i],
        ...Object.fromEntries(c.results.map((row, j) => [String(row.algorithm), paths[j][i]])),
      })),
    )
    add('销量与能源依据', c.observations)
  } else if (r) {
    add('滚动回测指标', r.scores)
    add(
      selected.value?.kind === 'battery' ? '装车量与乘用车折算（GWh）' : '销量预测与对照结果（辆）',
      r.series,
    )
    add('对照模型指标', r.reference)
    add('样本外实绩核验', r.later)
    add('车系样本区间', r.vehicles, ['vehicle', 'month', 'sales', 'low', 'high'])
    add('每个起点的预测明细', r.details)
    add('外部特征', r.events)
    add('逐月对账', r.checks)
  }
  return sections
})
const metrics = computed(() =>
  Object.keys(selected.value?.metrics || {}).filter(
    (k) => !!labels[k] && typeof selected.value?.metrics[k] === 'number',
  ),
)
</script>

<template>
  <div class="stack">
    <nav class="toolbar" aria-label="报告视图">
      <button :class="{ primary: !catalog }" :aria-pressed="!catalog" @click="catalog = false">
        <FileStack :size="16" />{{ scope }}
      </button>
      <button :class="{ primary: catalog }" :aria-pressed="catalog" @click="catalog = true">
        <BookOpen :size="16" />算法目录
      </button>
      <small class="push">历史报告按保存时的数据版本展示</small>
    </nav>

    <section v-if="catalog" class="panel stack">
      <h2>算法及适用条件</h2>
      <p class="muted">最短训练期是单个模型所需的历史长度。比较多个销量模型需至少 22 个月连续观测。</p>
      <Feedback :error="directoryError" :loading="reading" :on-retry="refreshAlgorithms" />
      <div v-if="algorithms" class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>算法</th>
              <th>使用场景</th>
              <th>最短训练期</th>
              <th>可用状态</th>
              <th v-if="session.analyst">运行条件</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="a in algorithms.items" :key="a.kind + a.name">
              <td>
                <b>{{ a.name }}</b><br /><small>{{ a.family }}</small>
              </td>
              <td>{{ types[a.kind] }}</td>
              <td>{{ a.min_train_months }} 个月</td>
              <td>
                <span class="tag" :class="a.available ? 'good' : 'warn'">{{
                  a.available ? '可用' : '不可用'
                }}</span>
              </td>
              <td v-if="session.analyst" class="wrap">
                <details>
                  <summary>查看参数</summary>
                  <p v-if="a.reason">{{ a.reason }}</p>
                  <div v-for="dep in a.dependencies" :key="dep">
                    {{ dep }} <small>{{ a.libraries[dep] || '未识别版本' }}</small>
                  </div>
                  <code>{{ a.implementation }}</code>
                  <p>{{ text(a.parameters) }}</p>
                </details>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <template v-else>
      <ReportFilterPanel
        v-model="filters"
        :types="types"
        :versions="versions"
        :algorithms="algorithms?.items"
        :energies="session.filters"
        :loading="loading"
        :applied-count="appliedCount"
        :changed="changed"
        @apply="search"
        @reset="resetFilters"
      />
      <section class="panel stack">
        <header class="section-head">
          <h2 ref="resultsHeading" class="results-heading" tabindex="-1" aria-live="polite">
            实验记录 <span class="tag" v-if="index">{{ index.total }} 条</span>
          </h2>
          <small>时间按北京时间显示 · 下载保留原结果</small>
        </header>
        <Feedback
          :error="error || (!reportId && problem) || ''"
          :loading="loading"
          :empty="!index?.items.length"
          :on-retry="() => loadPage()"
        />
        <div v-if="index?.items.length" class="table-wrap report-list">
          <table>
            <thead>
              <tr>
                <th>编号</th>
                <th>实验名称</th>
                <th>算法</th>
                <th class="num">RMSE</th>
                <th>执行人 / 保存时间</th>
                <th>可见范围</th>
                <th>报告</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in index.items" :key="r.id">
                <td class="report-id">#{{ r.id }}</td>
                <td class="wrap report-name">
                  <template v-if="r.integrity_error"
                    >{{ r.title }} <span class="tag warn">快照校验失败</span></template
                  >
                  <template v-else>
                    <button class="link title" @click="open(r.id)">{{ r.title }}</button><br />
                    <small>{{ types[r.kind] }} · {{ r.config.as_of || '截止月未知' }}</small>
                    <span v-if="r.summary_only" class="tag warn">仅摘要</span>
                  </template>
                </td>
                <td class="report-model">
                  {{ r.algorithm || '—' }}<br /><small>{{ version(r) }}</small>
                </td>
                <td class="num report-metric">
                  <small aria-hidden="true">RMSE</small>
                  {{ fmt(number(r.metrics.rmse)) }} <small>{{ unit(r) }}</small>
                </td>
                <td class="report-author">
                  {{ r.username }}<br /><small>{{ dateTime(r.created_at) }}</small>
                </td>
                <td class="report-status">
                  <span class="tag" :class="{ good: r.status === 'published' }">{{
                    r.status === 'published' ? '已发布' : '私有'
                  }}</span>
                </td>
                <td class="report-actions">
                  <div v-if="!r.integrity_error" class="toolbar">
                    <button @click="open(r.id)">详情</button
                    ><button :disabled="busy" @click="saveFile(r, 'xlsx')">
                      <Download :size="14" />Excel
                    </button>
                  </div>
                  <button
                    v-else-if="session.admin && r.status === 'published'"
                    :disabled="busy"
                    @click="publish(r)"
                  >
                    撤回发布
                  </button>
                  <small v-else>暂不可用</small>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-if="session.analyst && index?.total === 0" class="muted">
          可在 <RouterLink to="/forecast">需求预测</RouterLink>、
          <RouterLink to="/compare">模型评估与比较</RouterLink> 或
          <RouterLink to="/research">专题研究</RouterLink> 中运行实验并保存报告。
        </p>
        <nav v-if="pages > 1" aria-label="实验记录分页" class="toolbar compact-controls report-pages">
          <button :disabled="page <= 1 || loading" @click="turnPage(page - 1)">上一页</button>
          <span aria-live="polite">第 {{ page }} / {{ pages }} 页</span>
          <button :disabled="page >= pages || loading" @click="turnPage(page + 1)">下一页</button>
        </nav>
      </section>
    </template>

    <Modal
      v-if="reportId"
      :key="reportId"
      :title="'实验 #' + reportId + ' · ' + (selected?.title || '快照详情')"
      @close="open()"
    >
      <div class="stack">
        <Feedback :error="failed" :loading="opening" :on-retry="readDetail" />
        <template v-if="selected">
          <div class="toolbar">
            <span class="tag" :class="{ good: selected.status === 'published' }">{{
              selected.status === 'published' ? '已发布' : '私有'
            }}</span>
            <button v-if="session.admin" :disabled="busy" @click="publish(selected)">
              {{ selected.status === 'published' ? '撤回发布' : '发布报告' }}
            </button>
            <button
              v-if="session.analyst && selected.can_rerun"
              :disabled="busy"
              @click="rerun(selected)"
            >
              <RotateCcw :size="15" />按原输入重跑
            </button>
            <button class="push" :disabled="busy" @click="saveFile(selected, 'md')">
              <Download :size="15" />Markdown
            </button>
            <button
              v-if="single"
              id="downloadSinglePdf"
              :disabled="busy"
              @click="saveFile(selected, 'pdf')"
            >
              <Download :size="15" />PDF
            </button>
            <button class="primary" :disabled="busy" @click="saveFile(selected, 'xlsx')">
              <Download :size="15" />Excel
            </button>
          </div>
          <Feedback :error="problem" :loading="busy" label="正在处理报告…" />
          <p v-if="selected.summary_only" class="notice">
            仅摘要。该记录没有保留完整实验明细，无法重跑。
          </p>
          <p v-else-if="session.analyst && !selected.can_rerun" class="notice">
            此历史明细缺少完整的输入校验记录，无法重跑。
          </p>
          <div v-if="selected.parent_id" class="toolbar">
            重跑来源
            <button v-if="selected.can_open_parent" class="link" @click="open(selected.parent_id)">
              实验 #{{ selected.parent_id }}
            </button>
            <span v-else>实验 #{{ selected.parent_id }}（当前不可查看）</span>
          </div>
          <dl class="facts conditions">
            <div>
              <dt>实验对象 · {{ types[selected.kind] }}</dt>
              <dd>{{ selected.vehicle }} · {{ selected.energy_type || '能源不限' }}</dd>
            </div>
            <div>
              <dt>执行人 · {{ selected.config.executed_at ? '执行' : '保存' }}时间（北京）</dt>
              <dd>
                {{ selected.config.executed_by || selected.username }} ·
                {{ dateTime(selected.config.executed_at || selected.created_at) }}
              </dd>
            </div>
            <div>
              <dt>市场数据版本</dt>
              <dd>{{ single?.version || version(selected) }}</dd>
            </div>
            <div>
              <dt>{{ single ? '最终模型训练期' : research ? '初始训练期' : '训练期' }}</dt>
              <dd>{{ range(selected.config.train_start, selected.config.train_end) }}</dd>
            </div>
            <div>
              <dt>{{ single ? '留出验证期' : '测试期' }}</dt>
              <dd>
                {{
                  single ? validationRange : range(selected.config.test_start, selected.config.test_end)
                }}
              </dd>
            </div>
            <div>
              <dt>外推期数 · 实验截止月</dt>
              <dd>
                {{ selected.config.stale ? '仅回测' : selected.horizon + ' 个月' }} ·
                {{ selected.config.as_of || '未记录' }}
              </dd>
            </div>
          </dl>
          <section v-if="single && singleChart" id="singleReport" class="stack">
            <header class="section-head">
              <h3>单车预测 · {{ single.model }}</h3>
              <small>{{ single.maker }} · {{ single.vehicle }} · {{ single.mode }}</small>
            </header>
            <p class="notice">{{ single.conclusion }}</p>
            <p>{{ single.selection_note }}</p>
            <h3>历史销量与预测趋势 <small>实线为实际销量，虚线为预测销量</small></h3>
            <LineChart id="singleForecastChart" v-bind="singleChart" unit="辆" />
            <p class="muted">{{ single.note.replace(single.selection_note, '') }}</p>
            <div class="table-wrap">
              <table id="singleForecastTable">
                <thead>
                  <tr>
                    <th>月份</th>
                    <th class="num">预测销量（辆）</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(month, i) in single.forecast_labels" :key="month">
                    <td>{{ month }}</td>
                    <td class="num">{{ fmt(single.forecast_values[i]) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <InventoryPlan
              v-if="session.analyst && selected.can_rerun && single.forecast_labels.length"
              :key="selected.id"
              :run-id="selected.id"
              :forecast="single"
            />
            <details>
              <summary>历史实际销量 · {{ single.history_labels.length }} 个月</summary>
              <div class="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>月份</th>
                      <th class="num">实际销量（辆）</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="(month, i) in single.history_labels" :key="month">
                      <td>{{ month }}</td>
                      <td class="num">{{ fmt(single.history_values[i]) }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </details>
            <h3>留出验证指标</h3>
            <template v-if="single.metrics">
              <p>
                使用 {{ single.metrics.validation_model }} 验证最近
                {{ single.metrics.test_months }} 个月。
                <template v-if="single.metrics.validation_model !== single.model"
                  >验证与最终外推使用不同模型，误差仅反映验证模型的历史表现。</template
                >
              </p>
              <dl class="facts">
                <div>
                  <dt>MAE（辆）</dt>
                  <dd>{{ fmt(single.metrics.mae) }}</dd>
                </div>
                <div>
                  <dt>RMSE（辆）</dt>
                  <dd>{{ fmt(single.metrics.rmse) }}</dd>
                </div>
                <div>
                  <dt>MAPE</dt>
                  <dd>{{ pct(single.metrics.mape) }}</dd>
                </div>
                <div>
                  <dt>sMAPE</dt>
                  <dd>{{ pct(single.metrics.smape) }}</dd>
                </div>
              </dl>
            </template>
            <p v-else class="muted">本次没有取得留出验证结果，暂无可用误差指标。</p>
            <h3>数据来源与统计口径</h3>
            <p>{{ single.source_note }}</p>
            <p class="muted">{{ single.date_note }}</p>
            <ForecastOutcomes
              v-if="session.analyst"
              :key="[selected.id, session.version, session.revision].join('-')"
              :run-id="selected.id"
            />
          </section>
          <div v-else class="section-head">
            <h3>
              {{ compare ? '本次测试区间 RMSE 最低算法' : '记录算法' }} ·
              {{ selected.algorithm || '无' }}
            </h3>
            <small>MAE 和 RMSE 单位为 {{ unit(selected) }}</small>
          </div>
          <div class="toolbar" v-if="!single && metrics.length">
            <span class="tag" v-for="key in metrics" :key="key"
              >{{ labels[key] || key }} {{ display(selected.metrics, key) }}</span
            >
          </div>
          <p v-if="compare || research" class="notice">
            {{
              compare?.protocol ||
              research?.protocol?.replace(
                '教师原值单独展示，系统使用独立岭回归，非教师模型的精确复刻。',
                '对照预测单独展示，销量回归和特征修正使用独立拟合的岭回归。',
              )
            }}
          </p>
          <LineChart v-if="chart" v-bind="chart" :unit="unit(selected)" />
          <details v-for="(section, i) in tables" :key="section.name" :open="i === 0">
            <summary>{{ section.name }} · {{ section.rows.length }} 条</summary>
            <div class="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th v-for="k in section.keys" :key="k">{{ labels[k] || researchLabel(k) }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(r, n) in section.rows" :key="n">
                    <td v-for="k in section.keys" :key="k" :class="{ wrap: String(r[k]).length > 28 }">
                      {{ display(r, k) }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </details>
          <details v-if="session.analyst">
            <summary>实验复现信息</summary>
            <div class="stack">
              <p v-if="!selected.config.parameters" class="muted">该记录未保存模型参数。</p>
              <dl v-else class="facts">
                <div v-for="(value, key) in selected.config.parameters" :key="key">
                  <dt>{{ key }}</dt>
                  <dd>
                    <code>{{ text(value) }}</code>
                  </dd>
                </div>
              </dl>
              <p>参数版本 · {{ selected.spec_revision || '未单独记录' }}</p>
              <p v-if="selected.config.libraries">依赖版本 · {{ text(selected.config.libraries) }}</p>
              <p v-if="selected.config.added_months?.length">
                增量月份 · {{ selected.config.added_months.join('、') }}
              </p>
              <p v-if="selected.config.base_file_digest">
                销量来源校验值 · <code>{{ selected.config.base_file_digest }}</code>
              </p>
              <p v-if="selected.config.specs_file_digest">
                配置来源校验值 · <code>{{ selected.config.specs_file_digest }}</code>
              </p>
              <p v-if="research?.inputs?.book">
                研究档案校验值<br /><code>{{ research.inputs.book.sha256 }}</code>
              </p>
              <p v-if="research?.inputs?.supplement_hash">
                补充资料校验值 ·
                {{ research.inputs.release_id ? '批次 #' + research.inputs.release_id : '基准补充资料'
                }}<br /><code>{{ research.inputs.supplement_hash }}</code>
              </p>
              <p v-if="selected.config.version_digest">
                完整版本摘要 · <code>{{ selected.config.version_digest }}</code>
              </p>
              <p
                v-else-if="
                  selected.config.source_digest &&
                  selected.config.source_digest !== selected.config.input_digest
                "
              >
                历史实验摘要 · <code>{{ selected.config.source_digest }}</code>
              </p>
              <p v-if="selected.config.input_digest">
                输入摘要 · <code>{{ selected.config.input_digest }}</code>
              </p>
            </div>
          </details>
        </template>
      </div>
    </Modal>
  </div>
</template>

<style scoped>
.report-metric small:first-child {
  display: none;
}
.results-heading {
  scroll-margin-top: 85px;
}
@media (min-width: 830px) and (max-width: 1150px) {
  .report-list :is(th, td) {
    padding-inline: 6px;
  }
  .report-name {
    min-width: 156px;
  }
}
@media (max-width: 829px) {
  .report-list {
    max-height: none;
    overflow: visible;
    border: none;
  }
  .report-list table,
  .report-list tbody {
    display: block;
  }
  /* 表头保留给辅助技术。窄屏将每条记录的指标、来源和操作排入同一行宽。 */
  .report-list thead {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
  }
  .report-list tbody tr {
    display: grid;
    grid-template-columns: minmax(0, max-content) minmax(0, 1fr) auto;
    grid-template-areas:
      'id name status'
      'model model metric'
      'author author actions';
    gap: 8px;
    align-items: center;
    padding: 14px 0;
    border-top: 1px solid var(--line);
  }
  .report-list td {
    min-width: 0;
    max-width: none;
    padding: 0;
    white-space: normal;
    overflow-wrap: anywhere;
    border: none;
  }
  .report-list .report-id {
    grid-area: id;
    color: var(--muted);
    align-self: start;
    margin-top: 3px;
    max-width: 5em;
  }
  .report-name {
    grid-area: name;
  }
  .report-name .title {
    font-size: 14px;
    min-height: 24px;
    padding: 0;
    overflow-wrap: anywhere;
  }
  .report-status {
    grid-area: status;
    justify-self: end;
    align-self: start;
  }
  .report-model {
    grid-area: model;
  }
  .report-metric {
    grid-area: metric;
  }
  .report-metric small:first-child {
    display: block;
  }
  .report-author {
    grid-area: author;
    color: var(--muted);
  }
  .report-actions {
    grid-area: actions;
    justify-self: end;
  }
  .report-pages {
    justify-content: space-between;
  }
  .report-actions button,
  .report-pages button {
    min-height: 38px;
    font-size: 13px;
  }
}
@media (min-width: 620px) and (max-width: 829px) {
  .report-list tbody tr {
    grid-template-columns: auto minmax(0, 1fr) minmax(0, 1fr) auto;
    grid-template-areas:
      'id name model status'
      '. author metric actions';
  }
  .report-metric {
    text-align: left;
  }
}
@media (min-width: 830px) {
  .conditions {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
.title {
  white-space: normal;
  text-align: left;
  padding-left: 0;
}
details {
  border-top: 1px solid var(--line);
  padding-top: 14px;
}
td details {
  padding: 0;
  border: 0;
}
summary {
  color: var(--blue);
}
</style>
