<script setup lang="ts">
import { ref, watch, computed } from 'vue'
import { query } from '../api'
import { useLoad, fmt, pct } from '../api/view'
import type { Score } from '../api/research'
import AdminPagination from './AdminPagination.vue'
import Feedback from './Feedback.vue'
import SortTh from './SortTh.vue'

interface Entry {
  id: number
  vehicle: string
  title: string
  algorithm: string
  horizon: number
  data_version: string
  config: {
    as_of?: string
    test_start?: string
    test_end?: string
    parameters?: { gate?: number; method?: string }
    version_digest?: string
  }
  metrics: Score
  integrity_error?: boolean
}
const kind = ref('rolling')
const unit = computed(() => (kind.value === 'rolling' ? '辆' : 'GWh'))
const keyword = ref('')
const applied = ref('')
const size = ref(10)
const page = ref(1)
const { load, data, loading, error } = useLoad<{ items: Entry[]; total: number }>()
const selected = ref<Entry[]>([])
const order = ref<'asc' | 'desc'>('asc')
type Field = 'mae' | 'rmse' | 'wape' | 'smape'
const metric = ref<Field>('wape')
const fields: Field[] = ['mae', 'rmse', 'wape', 'smape']
const mixed = computed(() => {
  if (selected.value.length < 2) return false
  const signatures = selected.value.map((r) => [
    r.vehicle,
    r.config.test_start,
    r.config.test_end,
    r.metrics.count,
    r.config.version_digest,
  ])
  return (
    signatures.some((s) => s.some((value) => value == null)) ||
    new Set(signatures.map((s) => JSON.stringify(s))).size > 1
  )
})
const sorted = computed(() =>
  [...selected.value].sort((a, b) => {
    const x = a.metrics[metric.value],
      y = b.metrics[metric.value]
    if (x == null || y == null) return Number(x == null) - Number(y == null)
    return (x - y) * (order.value === 'asc' ? 1 : -1)
  }),
)
function sort(field: string) {
  order.value = metric.value === field && order.value === 'asc' ? 'desc' : 'asc'
  metric.value = field as Field
}
function refresh() {
  return load(
    '/api/forecast-runs' +
      query({
        kind: kind.value,
        vehicle: applied.value,
        compact: 1,
        page: page.value,
        page_size: size.value,
      }),
  )
}
function clear() {
  selected.value = []
  keyword.value = applied.value = ''
  page.value = 1
  order.value = 'asc'
  metric.value = 'wape'
  size.value = 10
}
function search() {
  const q = keyword.value.trim()
  if (applied.value === q && page.value === 1) return refresh()
  applied.value = q
  page.value = 1
}
function toggle(entry: Entry) {
  const i = selected.value.findIndex((row) => row.id === entry.id)
  if (i >= 0) selected.value.splice(i, 1)
  else if (selected.value.length < 6) selected.value.push(entry)
}
watch(
  kind,
  () => {
    clear()
  },
  { flush: 'sync' },
)
watch(size, () => (page.value = 1), { flush: 'sync' })
watch([kind, applied, page, size], refresh, { immediate: true })
</script>
<template>
  <section class="panel stack">
    <header class="section-head">
      <h2>实验结果及指标对比</h2>
      <RouterLink to="/reports">报告中心 ↗</RouterLink>
    </header>
    <form class="toolbar" @submit.prevent="search">
      <label
        >研究类型<select v-model="kind">
          <option value="rolling">车型两阶段回测</option>
          <option value="battery">全国装车量</option>
        </select></label
      >
      <label>研究对象<input type="search" placeholder="搜索已保存的研究对象" v-model="keyword" /></label
      ><button>查询</button>
      <button
        type="button"
        :disabled="
          !selected.length &&
          !keyword &&
          !applied &&
          page === 1 &&
          size === 10 &&
          order === 'asc' &&
          metric === 'wape'
        "
        @click="clear"
      >
        重置
      </button>
    </form>
    <Feedback
      :loading="loading"
      :error="error"
      :on-retry="refresh"
      :empty="!data?.items.length"
      empty-text="暂无匹配的实验，请先在单车两阶段或动力电池研究中保存实验。"
    />
    <template v-if="data?.items.length">
      <p class="note">
        可跨页选择最多 6
        条同类实验。比较时请核对对象、训练截止月与评估样本量，不同样本的绝对误差不能直接判定模型优劣。
      </p>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>对比</th>
              <th>实验</th>
              <th>训练截止</th>
              <th>数据版本</th>
              <th>样本外预测期</th>
              <th>评估点</th>
            </tr>
          </thead>
          <tbody id="metricRuns">
            <tr v-for="r in data.items" :key="r.id">
              <td>
                <input
                  type="checkbox"
                  :aria-label="'对比实验 ' + r.id"
                  :disabled="
                    r.integrity_error || (!selected.some((s) => s.id === r.id) && selected.length >= 6)
                  "
                  :checked="selected.some((s) => s.id === r.id)"
                  @change="toggle(r)"
                />
              </td>
              <td>
                <RouterLink :to="{ path: '/reports', query: { id: r.id } }"
                  >#{{ r.id }} {{ r.title }}</RouterLink
                >
              </td>
              <td>{{ r.config.as_of || '—' }}</td>
              <td>{{ r.data_version }}</td>
              <td>{{ r.horizon }} 个月</td>
              <td>{{ r.metrics.count ?? '—' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <AdminPagination
        v-model:page-size="size"
        :sizes="[10, 20, 50]"
        :page="page"
        :total="data.total"
        :disabled="loading"
        @go="page = $event"
      />
    </template>
    <template v-if="selected.length">
      <div class="section-head">
        <h2>已选实验 · {{ selected.length }}</h2>
        <small>使用保存时的回测指标，MAE、RMSE 单位为{{ unit }}</small>
      </div>
      <p class="note">
        汇总 1、3、6 个月完整路径的逐步误差，重叠月份重复计分。样本外预测期不参与历史评分。
      </p>
      <p v-if="mixed" class="notice" role="status">
        所选实验的研究对象、测试期、点数或版本存在差异或信息缺失。排序供查阅，不能据此判断哪个模型更好。
      </p>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>实验对象</th>
              <th>历史测试期</th>
              <th>计分点</th>
              <th>方法或系数</th>
              <SortTh
                v-for="f in fields"
                :key="f"
                :field="f"
                :label="f === 'smape' ? 'sMAPE' : f.toUpperCase()"
                :sort="metric"
                :order="order"
                @select="sort"
              />
              <th>操作</th>
            </tr>
          </thead>
          <tbody id="metricComparison">
            <tr v-for="r in sorted" :key="r.id">
              <td>#{{ r.id }} {{ r.vehicle }}</td>
              <td>{{ r.config.test_start ?? '—' }} 至 {{ r.config.test_end ?? '—' }}</td>
              <td>{{ r.metrics.count ?? '—' }}</td>
              <td>
                {{
                  kind === 'rolling'
                    ? '特征修正 × ' + (r.config.parameters?.gate ?? '—')
                    : r.config.parameters?.method || r.algorithm
                }}
              </td>
              <td class="num">{{ fmt(r.metrics.mae) }}</td>
              <td class="num">{{ fmt(r.metrics.rmse) }}</td>
              <td class="num">{{ pct(r.metrics.wape == null ? null : 100 * r.metrics.wape) }}</td>
              <td class="num">{{ pct(r.metrics.smape == null ? null : 100 * r.metrics.smape) }}</td>
              <td><button class="link" @click="toggle(r)">移除</button></td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </section>
</template>
