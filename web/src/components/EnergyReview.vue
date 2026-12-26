<script setup lang="ts">
import { computed, ref } from 'vue'
import { ApiError, api, download, query } from '../api'
import { reviewKinds, type EnergyReview, type ReviewFilter } from '../api/energyReview'
import { fmt, pct, useAction, useLoad } from '../api/view'
import { useSession } from '../stores/session'
import AdminPagination from './AdminPagination.vue'
import Feedback from './Feedback.vue'
import SortTh from './SortTh.vue'

const props = defineProps<{ digest: string; months: string[] }>()
const emit = defineEmits<{ changed: [] }>()
const session = useSession()
const defaults = { start: '', end: '', q: '' }
const filters = ref({ ...defaults })
const applied = ref({ ...defaults })
const kind = ref<ReviewFilter>('all')
const gap = ref('')
const sort = ref('sales')
const order = ref<'asc' | 'desc'>('desc')
const size = ref(10)
const fingerprint = ref('')
const { data, loading, error, load } = useLoad<EnergyReview>()
const { perform, busy, problem } = useAction()
const summary = computed(() => data.value?.summary)
const pendingSales = computed(() =>
  data.value?.gaps.reduce((sum, g) => sum + (!gap.value || gap.value === g.key ? g.sales : 0), 0),
)
const sourceList = computed(() => {
  if (!data.value) return ''
  const { version_key, version_digest, review_digest, sources } = data.value
  return (
    'data:application/json;charset=utf-8,' +
    encodeURIComponent(JSON.stringify({ version_key, version_digest, review_digest, sources }, null, 2))
  )
})
const changed = computed(
  () =>
    filters.value.q !== applied.value.q ||
    filters.value.start !== applied.value.start ||
    filters.value.end !== applied.value.end,
)
const invalid = computed(() => filters.value.end && filters.value.start > filters.value.end)
function url(page: number, fmt = 'json') {
  return (
    '/api/data-quality/energy-review' +
    query({
      ...applied.value,
      kind: kind.value,
      gap: gap.value,
      sort: sort.value,
      order: order.value,
      version_digest: props.digest,
      review_digest: fingerprint.value,
      page,
      page_size: size.value,
      fmt,
    })
  )
}
function checkVersion(e: unknown, signal: AbortSignal) {
  if (!signal.aborted && e instanceof ApiError && e.status === 409) {
    fingerprint.value = ''
    emit('changed')
  }
}
function refresh(page = 1) {
  problem.value = ''
  return load(async (signal) => {
    try {
      const result = await api<EnergyReview>(url(page), { signal })
      if (result.version_key !== session.version || result.version_digest !== props.digest)
        throw new ApiError(409, '数据版本已变化')
      if (!signal.aborted) fingerprint.value = result.review_digest
      return result
    } catch (e) {
      checkVersion(e, signal)
      throw e
    }
  }, true)
}
function toggle(e: Event) {
  if ((e.target as HTMLDetailsElement).open && !data.value && !loading.value) void refresh()
}
function search() {
  if (invalid.value) return
  applied.value = { ...filters.value }
  changeKind()
}
function changeKind() {
  gap.value = ''
  void refresh()
}
function reset() {
  filters.value = { ...defaults }
  kind.value = 'all'
  sort.value = 'sales'
  order.value = 'desc'
  size.value = 10
  search()
}
function sortBy(field: string, numeric: boolean) {
  if (busy.value) return
  order.value =
    sort.value === field ? (order.value === 'asc' ? 'desc' : 'asc') : numeric ? 'desc' : 'asc'
  sort.value = field
  void refresh()
}
function exportCSV(monthly: boolean) {
  const filename = monthly ? '能源试算月报' : '能源补证记录'
  void perform(async (signal) => {
    try {
      await download(url(1, monthly ? 'monthly.csv' : 'records.csv'), filename + '.csv', signal)
    } catch (e) {
      checkVersion(e, signal)
      throw e
    }
  })
}
</script>

<template>
  <details id="energyReview" class="panel" @toggle="toggle">
    <summary>能源补证试算 · 正式与候选对照</summary>
    <div class="stack review">
      <p class="muted">
        用车系目录和实采配置重新核对未识别记录，新增实采配置的上市月、历史依据的生效月均不晚于销量月。试算不会改动正式销量、模型训练或历史实验。
      </p>
      <form class="toolbar" @submit.prevent="search">
        <label
          >车系或厂商<input
            id="energyReviewQuery"
            v-model.trim="filters.q"
            type="search"
            maxlength="120"
            placeholder="输入关键词"
        /></label>
        <label
          >开始月<select v-model="filters.start">
            <option value="">最早</option>
            <option v-for="m in months" :key="m">{{ m }}</option>
          </select></label
        >
        <label
          >结束月<select v-model="filters.end">
            <option value="">最新</option>
            <option v-for="m in months" :key="m">{{ m }}</option>
          </select></label
        >
        <button class="primary" type="submit" :disabled="!!invalid || loading || busy">查询试算</button>
        <button type="button" :disabled="loading || busy" @click="reset">重置</button>
      </form>
      <p v-if="invalid" class="error" role="alert">开始月不能晚于结束月</p>
      <p v-else-if="changed" class="notice" role="status">
        点击“查询试算”应用新条件，当前结果仍按上次查询显示。
      </p>
      <Feedback
        :error="error || problem"
        :loading="loading"
        :empty="!data?.monthly.length"
        empty-text="所选范围没有销量记录"
        :on-retry="error ? refresh : undefined"
        label="正在核对能源证据…"
      />
      <template v-if="summary && data && summary.rows && !error">
        <div class="section-head">
          <b
            >{{ data.monthly[0]?.month }} 至 {{ data.monthly.at(-1)?.month }} ·
            {{ fmt(summary.rows) }} 行 · 全部销量 {{ fmt(summary.sales) }} 辆</b
          >
          <button id="reviewMonthly" :disabled="busy || changed || loading" @click="exportCSV(true)">
            导出逐月试算 CSV
          </button>
        </div>
        <div class="table-wrap">
          <table aria-label="能源识别覆盖试算">
            <thead>
              <tr>
                <th>逐层纳入</th>
                <th class="num">本层行数</th>
                <th class="num">累计覆盖率</th>
                <th class="num">本层新能源（辆）</th>
                <th class="num">累计新能源（辆）</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>正式已识别</td>
                <td class="num">{{ fmt(summary.matched) }}</td>
                <td class="num">{{ pct(summary.matched_rate) }}</td>
                <td class="num">{{ fmt(summary.nev_sales) }}</td>
                <td class="num">{{ fmt(summary.nev_sales) }}</td>
              </tr>
              <tr>
                <td>加同名同厂候选</td>
                <td class="num">{{ fmt(summary.direct) }}</td>
                <td class="num">{{ pct(summary.direct_rate) }}</td>
                <td class="num">{{ fmt(summary.direct_nev_sales) }}</td>
                <td class="num">{{ fmt(summary.nev_sales + summary.direct_nev_sales) }}</td>
              </tr>
              <tr>
                <td>再加限定别名假设</td>
                <td class="num">{{ fmt(summary.alias) }}</td>
                <td class="num">{{ pct(summary.alias_rate) }}</td>
                <td class="num">{{ fmt(summary.alias_nev_sales) }}</td>
                <td class="num">
                  {{ fmt(summary.nev_sales + summary.direct_nev_sales + summary.alias_nev_sales) }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p class="notice">
          覆盖率按所选销量记录行数计算。限定别名仅用于衡量厂商名称差异的影响。另有
          {{ fmt(summary.group) }} 行只能判断为非新能源，计入后大类归属率为
          {{ pct(summary.direction_rate) }}，仍有
          {{ fmt(summary.pending) }} 行待核验。多动力车系不拆分单一动力销量。
        </p>
        <details id="reviewMonths">
          <summary>逐月影响 · {{ data.monthly.length }} 个月</summary>
          <div class="table-wrap">
            <table aria-label="逐月补证影响">
              <thead>
                <tr>
                  <th>月份</th>
                  <th class="num">样本行数</th>
                  <th class="num">销量（辆）</th>
                  <th class="num">正式覆盖</th>
                  <th class="num">同名同厂后</th>
                  <th class="num">再含别名</th>
                  <th class="num">大类归属</th>
                  <th class="num">待核验行数</th>
                  <th class="num">正式新能源（辆）</th>
                  <th class="num">同名同厂新增（辆）</th>
                  <th class="num">别名新增（辆）</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="m in data.monthly" :key="m.month">
                  <td>{{ m.month }}</td>
                  <td v-for="value in ['rows', 'sales'] as const" :key="value" class="num">
                    {{ fmt(m[value]) }}
                  </td>
                  <td
                    v-for="value in [
                      'matched_rate',
                      'direct_rate',
                      'alias_rate',
                      'direction_rate',
                    ] as const"
                    :key="value"
                    class="num"
                  >
                    {{ pct(m[value]) }}
                  </td>
                  <td
                    v-for="value in [
                      'pending',
                      'nev_sales',
                      'direct_nev_sales',
                      'alias_nev_sales',
                    ] as const"
                    :key="value"
                    class="num"
                  >
                    {{ fmt(m[value]) }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </details>
        <div class="toolbar">
          <label
            >证据明细 · {{ fmt(data.total) }} 行
            <select
              id="energyReviewKind"
              v-model="kind"
              :disabled="busy || loading"
              @change="changeKind"
            >
              <option v-for="(title, k) in reviewKinds" :key="k" :value="k">{{ title }}</option>
            </select></label
          >
          <label v-if="kind === 'pending' && data.gaps.length">
            待核验原因
            <select id="energyReviewGap" v-model="gap" :disabled="busy || loading" @change="refresh()">
              <option value="">全部原因 · {{ fmt(summary.pending) }} 行</option>
              <option v-for="g in data.gaps" :key="g.key" :value="g.key">
                {{ g.label }} · {{ fmt(g.rows) }} 行
              </option>
            </select>
          </label>
          <span class="muted">仅筛选原未识别记录，汇总不变</span>
          <button
            id="reviewRecords"
            class="push"
            :disabled="busy || changed || loading || !data.total"
            @click="exportCSV(false)"
          >
            导出全部明细 CSV
          </button>
        </div>
        <p v-if="kind === 'pending' && data.total && !loading" id="reviewPending" class="notice">
          所选原因涉及 {{ fmt(data.total) }} 条记录，共 {{ fmt(pendingSales) }} 辆，能源归属尚未确定。
          原因按涉及销量排序。晚于销量月的依据仅供追查，不计入补证。
        </p>
        <div v-if="data.items.length" class="table-wrap">
          <table aria-label="待核验记录逐行证据">
            <thead>
              <tr>
                <SortTh field="month" label="月份" :sort="sort" :order="order" @select="sortBy" />
                <SortTh
                  field="vehicle"
                  label="车系 / 厂商"
                  :sort="sort"
                  :order="order"
                  @select="sortBy"
                />
                <SortTh
                  field="sales"
                  label="销量（辆）"
                  :sort="sort"
                  :order="order"
                  numeric
                  @select="sortBy"
                />
                <th>原能源</th>
                <th>补证类别</th>
                <th>试算能源</th>
                <th>依据或保留原因</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="r in data.items"
                :key="[r.month, r.rank, r.vehicle_id, r.maker, r.vehicle].join('/')"
              >
                <td>{{ r.month }}</td>
                <td>
                  {{ r.vehicle }}<br /><small class="muted"
                    >{{ r.maker }} · {{ r.vehicle_id || '无编号' }}</small
                  >
                </td>
                <td class="num">{{ fmt(r.sales) }}</td>
                <td>{{ r.energy_type }}</td>
                <td>{{ reviewKinds[r.kind] }}</td>
                <td>{{ r.proposed || '—' }}</td>
                <td class="basis">
                  {{ r.evidence }}
                  <details v-if="r.trace">
                    <summary>查看来源定位</summary>
                    <small>{{ r.trace }}</small>
                  </details>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <Feedback v-else empty empty-text="当前范围没有这类待核验记录" />
        <AdminPagination
          v-if="data.total"
          :page="data.page"
          :total="data.total"
          :disabled="busy || loading"
          :sizes="[10, 20, 50]"
          v-model:page-size="size"
          @update:page-size="refresh()"
          @go="refresh"
        />
        <div v-if="!loading">
          已核对 {{ Object.keys(data.sources).length }} 份证据文件 ·
          <a :href="sourceList" download="能源补证校验清单.json">下载版本与证据校验清单</a>
        </div>
      </template>
    </div>
  </details>
</template>
<style scoped>
.review {
  margin-top: 14px;
  gap: 12px;
}
summary {
  cursor: pointer;
  font-weight: 600;
}
.review summary,
.review p {
  font-size: 13px;
}
.review .table-wrap {
  max-height: 360px;
}
.basis {
  min-width: 230px;
  max-width: 420px;
  white-space: normal;
}
.basis details {
  margin-top: 6px;
}
.basis small {
  white-space: pre-line;
  overflow-wrap: anywhere;
}
</style>
