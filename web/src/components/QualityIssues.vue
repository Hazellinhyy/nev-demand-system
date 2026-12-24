<script setup lang="ts">
import { computed, ref } from 'vue'
import { api, ApiError, query } from '../api'
import type { IssueKind, IssuesResponse, IssueRow } from '../api/quality'
import { fieldLabels } from '../api/market'
import { monthLabel } from '../api/terms'
import { fmt, useLoad } from '../api/view'
import { useSession } from '../stores/session'
import Modal from './Modal.vue'
import Feedback from './Feedback.vue'

const props = defineProps<{ digest: string; months: string[] }>()
const emit = defineEmits<{ changed: [] }>()
const session = useSession()
const kinds: Record<IssueKind, string> = {
  unclassified: '能源待核验',
  unmatched: '未匹配',
  pending: '多种能源待核验',
  unknown: '未知类别',
  missing: '核心字段缺失',
  gap: '车系销量缺月',
  volatility: '销量异常波动',
  ambiguous: '车系身份歧义',
  multi_rank: '同月多排名组',
}
function evidence(row: IssueRow) {
  return [...new Set([row.reason, row.evidence])]
    .filter((text) => text && text !== row.issue_note)
    .join(' · ')
}
const opened = ref(false)
const filters = ref({ kind: 'unclassified' as IssueKind, month: '', maker: '', q: '' })
const applied = ref({ ...filters.value })
const grouped = computed(() => applied.value.kind === 'multi_rank')
const { data, error, loading, load, reset } = useLoad<IssuesResponse>()
const page = ref(1)
const pageCount = computed(() => (data.value ? Math.ceil(data.value.total / data.value.page_size) : 0))

function close() {
  reset()
  opened.value = false
}
function refresh(n = page.value) {
  page.value = n
  const path =
    '/api/data-quality/issues' +
    query({
      ...applied.value,
      page: n,
      page_size: 20,
      version_digest: props.digest,
    })
  return load(async (signal) => {
    try {
      const result = await api<IssuesResponse>(path, { signal })
      if (result.version_digest !== props.digest || result.version_key !== session.version)
        throw new ApiError(409, '数据版本已变化')
      return result
    } catch (e) {
      if (!signal.aborted && e instanceof ApiError && e.status === 409) {
        close()
        emit('changed')
      }
      throw e
    }
  })
}
function submit() {
  applied.value = { ...filters.value }
  void refresh(1)
}
function open(kind?: IssueKind, month?: string) {
  if (!session.analyst) return
  opened.value = true
  filters.value = { ...applied.value }
  if (kind || month) {
    filters.value = { kind: kind ?? 'unclassified', month: month ?? '', maker: '', q: '' }
    submit()
  } else void refresh()
}
defineExpose({ open })
</script>

<template>
  <Modal v-if="opened" title="销量记录核对" @close="close">
    <div class="stack">
      <p class="muted">按月份、厂商、车系、排名和编号排序。核对配置时还需确认动力类型与上市时间。</p>
      <form class="filters" @submit.prevent="submit">
        <label
          >核对内容<select v-model="filters.kind" id="issueKind">
            <option v-for="(title, key) in kinds" :key="key" :value="key">{{ title }}</option>
          </select></label
        >
        <label
          >月份<select v-model="filters.month" id="issueMonth">
            <option value="">全部月份</option>
            <option v-for="m in months" :key="m" :value="m">{{ monthLabel(m) }}</option>
          </select></label
        >
        <label>厂商<input v-model.trim="filters.maker" maxlength="60" placeholder="完整厂商名" /></label>
        <label
          >关键词<input v-model.trim="filters.q" maxlength="60" placeholder="车系、编号或厂商"
        /></label>
        <button type="submit" class="primary">查询记录</button>
      </form>
      <Feedback :error="error" :loading="loading" :empty="data?.total === 0" :on-retry="refresh" />
      <template v-if="data">
        <div class="toolbar">
          <b
            >{{ kinds[data.kind] }} · {{ data.month ? monthLabel(data.month) : '全部月份' }} ·
            {{ fmt(data.total) }} {{ grouped ? '组' : '条' }}</b
          >
          <span v-if="data.maker || data.q">{{ data.maker }} {{ data.q }}</span>
          <button class="push" :disabled="page <= 1" @click="refresh(page - 1)">上一页</button>
          <span v-if="pageCount">{{ page }} / {{ pageCount }}</span>
          <button :disabled="page >= pageCount" @click="refresh(page + 1)">下一页</button>
        </div>
        <div v-if="data.items.length" class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>月份</th>
                <th>车系 / 厂商</th>
                <th v-if="!grouped">编号 / 排名</th>
                <th v-if="!grouped">销量（辆）</th>
                <th>{{ grouped ? '组成员' : '原因与依据' }}</th>
                <th v-if="!grouped">新能源筛选</th>
                <th v-if="session.admin">复核</th>
              </tr>
            </thead>
            <tbody id="issueRows">
              <tr v-for="(row, i) in data.items" :key="i">
                <td>{{ monthLabel(row.month) }}</td>
                <td>
                  <b>{{ row.vehicle }}</b><br />{{ row.maker || '厂商缺失' }}
                </td>
                <td v-if="grouped">
                  <details>
                    <summary>查看 {{ row.members.length }} 条记录</summary>
                    <p v-for="(member, j) in row.members" :key="j" class="wrap">
                      {{ member.vehicle }} · {{ member.maker }} · 编号 {{ member.vehicle_id || '—' }} ·
                      排名 {{ fmt(member.rank) }} · {{ fmt(member.sales) }} 辆<br />
                      {{ member.energy_type }} ·
                      {{ member.included_in_nev ? '纳入新能源' : '不纳入新能源' }} ·
                      {{ evidence(member) }}
                    </p>
                  </details>
                </td>
                <template v-else>
                  <td>{{ row.vehicle_id || '—' }} / {{ fmt(row.rank) }}</td>
                  <td class="num">{{ fmt(row.sales) }}</td>
                  <td class="wrap">
                    <b v-if="row.missing_fields.length"
                      >缺少{{ row.missing_fields.map((k) => fieldLabels[k]).join('、') }}。
                    </b>
                    {{ row.issue_note }} <small v-if="evidence(row)">{{ evidence(row) }}</small>
                  </td>
                  <td>
                    {{ row.included_in_nev ? '纳入' : '不纳入' }}<br />{{ row.energy_type || '未注明' }}
                  </td>
                </template>
                <td v-if="session.admin">
                  <RouterLink
                    v-if="row.vehicle && row.vehicle.length <= 60"
                    :to="{ path: '/updates', query: { q: row.vehicle } }"
                    >核对配置</RouterLink
                  >
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
    </div>
  </Modal>
</template>

<style scoped>
.filters {
  display: grid;
  gap: 10px;
  grid-template-columns: repeat(4, minmax(0, 1fr)) auto;
  align-items: end;
}
label {
  font-size: 12px;
}
.filters input {
  width: 100%;
}
td small {
  display: block;
}
td.wrap {
  min-width: 225px;
}
@media (max-width: 860px) {
  .filters {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .filters button {
    grid-column: 1/-1;
  }
}
@media (max-width: 520px) {
  .filters input,
  .filters select {
    padding-inline: 5px;
  }
  .toolbar b {
    flex-basis: 100%;
  }
}
</style>
