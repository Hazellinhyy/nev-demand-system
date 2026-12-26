<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ArrowDownToLine } from '@lucide/vue'
import { download } from '../api'
import { fmt, useAction, useLoad } from '../api/view'
import { type Study, type StudyRow, methods } from '../api/validation'
import AdminPagination from './AdminPagination.vue'
import Feedback from './Feedback.vue'
import Modal from './Modal.vue'
import ValidationTable from './ValidationTable.vue'

const path = '/api/forecast/recommendation/study'
const { data, load, loading, error } = useLoad<Study>()
const { perform, busy, problem } = useAction()
const fetchStudy = () => load(path)
function toggle(event: Event) {
  if ((event.target as HTMLDetailsElement).open && !data.value && !loading.value) void fetchStudy()
}
const selected = ref<StudyRow>()
const status = ref('')
const q = ref('')
const by = ref('worse')
const page = ref(1)
const size = ref(10)
const labels = { paired: '实绩完整', unmatched: '实绩未配齐', unavailable: '选模未完成' }
const delta = (row: StudyRow) =>
  row.metrics?.selected && row.metrics.average
    ? row.metrics.selected.mae - row.metrics.average.mae
    : null
const matches = computed(() => {
  const needle = q.value.trim().toLowerCase()
  return (data.value?.records ?? [])
    .filter(
      (r) =>
        (!status.value || r.status === status.value) &&
        [r.vehicle, r.maker, r.algorithm].some((v) => v?.toLowerCase().includes(needle)),
    )
    .sort((a, b) => {
      const left = delta(a),
        right = delta(b)
      if (by.value === 'name') return a.vehicle.localeCompare(b.vehicle, 'zh')
      if (left == null || right == null) return Number(left == null) - Number(right == null)
      return (left - right) * (by.value === 'better' ? 1 : -1)
    })
})
const current = computed(() =>
  matches.value.slice((page.value - 1) * size.value, page.value * size.value),
)
const baseCount = computed(() =>
  data.value
    ? data.value.records.length + Object.values(data.value.rejected).reduce((a, b) => a + b, 0)
    : 0,
)
watch([q, status, by, size], () => {
  page.value = 1
})
function reset() {
  q.value = ''
  status.value = ''
  by.value = 'worse'
  page.value = 1
  size.value = 10
}
function save() {
  return perform((signal) => download(path, 'nev_recommendation_study.json', signal))
}
</script>
<template>
  <details class="panel" id="modelStudy" @toggle="toggle">
    <summary>多车外部检验 · 原八模型规则与简单基线</summary>
    <Feedback :loading="loading" :error="error" :on-retry="fetchStudy" />
    <div v-if="data" class="stack study">
      <header class="section-head">
        <div>
          <h2>固定历史实验<small>全体入选车系 · 不随当前页面筛选变化</small></h2>
          <p class="note">
            截至 {{ data.cutoff }} 冻结三个月预测，按车型与厂商逐月匹配 {{ data.test_months[0] }} 至
            {{ data.test_months.at(-1) }}
            公开榜单。使用回溯整理的车型名称与能源分类，属于事后时间顺序检验。
          </p>
        </div>
        <button type="button" @click="save" :disabled="busy">
          <ArrowDownToLine :size="15" />下载完整实验
        </button>
      </header>
      <Feedback :error="problem" />
      <p class="note">
        基准版新能源样本共 {{ baseCount }} 个车系，排除同名歧义、缺末月或历史不足 17 个月后，{{
          data.records.length
        }}
        个入选。{{ data.summary.counts.unmatched }} 个未配齐实绩，{{
          data.summary.counts.unavailable
        }}
        个未完成预测。下表仅对照 {{ data.summary.counts.paired }} 个共同样本、{{ data.summary.n_points }}
        个车系月。
      </p>
      <ValidationTable id="cohortScores" :values="data.summary.pooled" pooled />
      <div class="notice">
        按逐车 MAE 与三个月移动平均对比，滚动选模在
        <b>{{ data.summary.by_vehicle_mae.average.win }}</b> 个车系误差更小，
        <b>{{ data.summary.by_vehicle_mae.average.tie }}</b> 个持平，
        <b>{{ data.summary.by_vehicle_mae.average.loss }}</b> 个更大。此次总体 MAE
        {{
          data.summary.pooled.selected.mae > data.summary.pooled.average.mae
            ? '高于'
            : data.summary.pooled.selected.mae < data.summary.pooled.average.mae
              ? '低于'
              : '等于'
        }}移动平均。只有一个预测起点，不能据此判定其他时期的优劣。
      </div>
      <p class="note">
        柱越短，绝对误差越小。MAPE 跳过实绩为零的月份，小销量会放大百分比。WAPE
        为绝对误差合计除以实绩合计。下方检索只影响逐车明细。
      </p>
      <div class="toolbar">
        <label
          >检索<input type="search" v-model="q" placeholder="车系、厂商或算法" id="studyQuery"
        /></label>
        <label
          >匹配情况<select v-model="status" id="studyStatus">
            <option value="">全部</option>
            <option v-for="(label, key) in labels" :key="key" :value="key">{{ label }}</option>
          </select></label
        >
        <label
          >按 MAE 差值排序<select v-model="by">
            <option value="worse">误差增加较多的在前</option>
            <option value="better">误差降低较多的在前</option>
            <option value="name">按车系名</option>
          </select></label
        >
        <button type="button" @click="reset">重置明细</button>
        <small>{{ matches.length }} 个车系</small>
      </div>
      <Feedback :empty="!matches.length" empty-text="没有匹配的车系，请调整检索条件。" />
      <template v-if="matches.length">
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>车系 / 厂商</th>
                <th>选出算法</th>
                <th>状态</th>
                <th class="num">选模 MAE（辆）</th>
                <th class="num">移动平均 MAE（辆）</th>
                <th class="num">差值（辆）</th>
                <th>实绩与预测</th>
              </tr>
            </thead>
            <tbody id="studyRecords">
              <tr v-for="r in current" :key="r.vehicle">
                <td>
                  {{ r.vehicle }}<small>{{ r.maker }}</small>
                </td>
                <td>{{ r.algorithm || '—' }}</td>
                <td>{{ labels[r.status] }}</td>
                <td class="num">{{ fmt(r.metrics?.selected?.mae) }}</td>
                <td class="num">{{ fmt(r.metrics?.average?.mae) }}</td>
                <td class="num">{{ fmt(delta(r)) }}</td>
                <td><button type="button" class="link" @click="selected = r">逐月核对</button></td>
              </tr>
            </tbody>
          </table>
        </div>
        <small>差值 = 选模 MAE − 移动平均 MAE。正数表示选模误差更大。</small>
        <AdminPagination
          :page="page"
          :total="matches.length"
          v-model:page-size="size"
          :sizes="[10, 20, 50]"
          :disabled="false"
          @go="page = $event"
        />
      </template>
    </div>
    <Modal
      v-if="data && selected"
      :title="selected.vehicle + ' · 外部检验'"
      @close="selected = undefined"
    >
      <div class="stack">
        <p>
          {{ selected.maker }} · {{ selected.train_start }} 至 {{ selected.train_end }} ·
          {{ labels[selected.status] }}
        </p>
        <p class="note">{{ selected.reason }} 缺失或不能唯一匹配的月份保留为空。</p>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>月份</th>
                <th class="num">实绩（辆）</th>
                <th v-for="[k, name] in methods" :key="k" class="num">{{ name }}（辆）</th>
              </tr>
            </thead>
            <tbody id="pairedMonths">
              <tr v-for="(m, i) in data.test_months" :key="m">
                <td>{{ m }}</td>
                <td class="num">{{ fmt(selected.actual[i]) }}</td>
                <td v-for="[k] in methods" :key="k" class="num">
                  {{ fmt(selected.predictions[k]?.[i]) }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <ValidationTable v-if="selected.metrics" :values="selected.metrics" />
      </div>
    </Modal>
  </details>
</template>
<style scoped>
.study {
  margin-top: 18px;
}
td small {
  display: block;
  color: var(--muted);
}
</style>
