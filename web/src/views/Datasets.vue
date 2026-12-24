<script setup lang="ts">
import { ref } from 'vue'
import { Upload, RefreshCw } from '@lucide/vue'
import { api, patch } from '../api'
import { dateTime, fmt, pct, size, useAction, useLoad } from '../api/view'
import { useSession } from '../stores/session'
import type { DatasetList, DatasetDetail } from '../api/datasets'
import Feedback from '../components/Feedback.vue'
import Modal from '../components/Modal.vue'

defineOptions({ name: 'DatasetsView' })

const session = useSession()
const { data, loading, error, load } = useLoad<DatasetList>()
const {
  data: item,
  loading: checking,
  error: checkError,
  load: inspect,
  reset,
} = useLoad<DatasetDetail>()
const { busy, problem, perform } = useAction()
const fileInput = ref<HTMLInputElement>()
const selected = ref<number>()
const note = ref('')
const refresh = () => load('/api/datasets')
const detail = () => inspect('/api/datasets/' + selected.value)
function show(id: number) {
  selected.value = id
  problem.value = ''
  return detail()
}
function close() {
  reset()
  selected.value = undefined
  problem.value = ''
}
function upload() {
  const file = fileInput.value?.files?.[0]
  if (!file) return
  const body = new FormData()
  body.append('file', file)
  note.value = ''
  return perform(async () => {
    const result = await api<{ id: number; original_name: string; usage_note: string }>(
      '/api/datasets/upload',
      { method: 'POST', body },
    )
    if (fileInput.value) fileInput.value.value = ''
    note.value = result.original_name + ' · ' + result.usage_note
    await Promise.all([refresh(), show(result.id)])
  })
}
function review(decision: 'approve' | 'reject') {
  const id = selected.value
  if (!id || !confirm('确定' + (decision === 'approve' ? '通过' : '驳回') + '归档 #' + id + ' 的审核？'))
    return
  return perform(async () => {
    const result = await patch<{ status: string; note: string }>(
      '/api/admin/datasets/' + id + '/review',
      { decision },
    )
    note.value = result.status + ' · ' + result.note
    await Promise.all([refresh(), selected.value === id && detail()])
  })
}
function remove() {
  const id = selected.value
  if (
    !id ||
    !item.value ||
    !confirm(
      '永久删除 #' + id + '「' + item.value.original_name + '」的归档和上传文件？此操作无法撤销。',
    )
  )
    return
  return perform(async () => {
    await api('/api/datasets/' + id, { method: 'DELETE' })
    close()
    note.value = '已删除归档 #' + id
    await refresh()
  })
}
void refresh()
</script>

<template>
  <div class="stack">
    <section class="panel stack">
      <header class="section-head">
        <h2>归档新数据</h2>
        <RouterLink to="/research">教师模板与对账 →</RouterLink>
      </header>
      <form class="toolbar" @submit.prevent="upload">
        <input
          ref="fileInput"
          id="datasetFile"
          type="file"
          required
          :disabled="busy"
          accept=".csv,.xlsx"
          aria-label="选择归档文件"
        />
        <button id="uploadDatasetBtn" class="primary" :disabled="busy">
          <Upload :size="16" />{{ busy && !selected ? '正在处理…' : '上传并校验' }}
        </button>
        <small>CSV 或 XLSX · 最大 50 MB</small>
        <button type="button" class="push" :disabled="loading || busy" @click="refresh">
          <RefreshCw :size="15" />刷新
        </button>
      </form>
      <p class="muted">{{ data?.note || '上传文件独立归档，保留系统基线。' }}</p>
      <p v-if="note" class="notice">{{ note }}</p>
      <p class="error" v-if="problem && !selected">{{ problem }}</p>
    </section>
    <Feedback :loading="loading" :error="error" :on-retry="refresh" />
    <template v-if="data">
      <section class="panel">
        <header class="section-head">
          <h2>上传档案</h2>
          <span class="tag">{{ data.items.length }} 份</span>
        </header>
        <Feedback :empty="!data.items.length" />
        <div class="table-wrap" v-if="data.items.length">
          <table>
            <thead>
              <tr>
                <th>文件</th>
                <th>来源</th>
                <th>版本</th>
                <th>行数</th>
                <th>大小</th>
                <th>上传人</th>
                <th>上传时间</th>
                <th>状态</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="a in data.items" :key="a.id">
                <td class="wrap">{{ a.original_name }}</td>
                <td>{{ a.source_type }}</td>
                <td>{{ a.version }}</td>
                <td>{{ fmt(a.row_count) }}</td>
                <td>{{ size(a.size_bytes) }}</td>
                <td>{{ a.uploader || a.username }}</td>
                <td>{{ dateTime(a.uploaded_at) }}</td>
                <td>
                  <span :class="['tag', a.status === '已审核通过' ? 'good' : 'warn']">{{
                    a.status
                  }}</span>
                </td>
                <td>
                  <button :disabled="busy" @click="show(a.id)">
                    {{ session.admin ? '详情与审核' : '查看详情' }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
      <section class="panel">
        <header class="section-head">
          <h2>系统资产</h2>
          <small>只读 · {{ data.system_assets.length }} 份</small>
        </header>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>文件</th>
                <th>来源</th>
                <th>时间范围</th>
                <th>行数</th>
                <th>状态</th>
                <th>用途</th>
                <th>版本</th>
                <th>更新时间</th>
                <th>大小</th>
                <th>SHA-256</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="a in data.system_assets" :key="a.asset_key">
                <td class="wrap">{{ a.name }}</td>
                <td>{{ a.source_type }}</td>
                <td>{{ a.time_range }}</td>
                <td>{{ fmt(a.row_count) }}</td>
                <td>
                  <span class="tag">{{ a.status }}</span>
                </td>
                <td class="wrap">{{ a.usage_scope }}</td>
                <td>{{ a.version }}</td>
                <td>{{ dateTime(a.updated_at) }}</td>
                <td>{{ size(a.size_bytes) }}</td>
                <td class="wrap">
                  <code>{{ a.sha256 }}</code>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>
    <Modal
      v-if="selected"
      :title="'归档 #' + selected + ' · ' + (item?.original_name || '质量检查')"
      @close="close"
    >
      <Feedback :loading="checking" :error="checkError" :on-retry="detail" />
      <div v-if="item" class="stack">
        <div class="toolbar">
          <span class="tag">{{ item.status }}</span>
          <small
            >{{ item.source_type }} · {{ item.version }} · {{ item.encoding }} ·
            {{ size(item.size_bytes) }}</small
          >
          <small class="push">{{ item.uploader }} 上传于 {{ dateTime(item.uploaded_at) }}</small>
        </div>
        <dl class="facts">
          <div>
            <dt>时间范围</dt>
            <dd>{{ item.time_range }}</dd>
          </div>
          <div>
            <dt>行数 / 列数</dt>
            <dd>{{ fmt(item.row_count) }} / {{ fmt(item.quality_report.column_count) }}</dd>
          </div>
          <div>
            <dt>检查行数</dt>
            <dd>{{ fmt(item.quality_report.sample_rows_checked) }}</dd>
          </div>
          <div>
            <dt>非空比例</dt>
            <dd>{{ pct(item.quality_report.non_null_rate) }}</dd>
          </div>
          <div>
            <dt>缺失单元格</dt>
            <dd>{{ fmt(item.quality_report.missing_cells) }}</dd>
          </div>
          <div>
            <dt>重复行</dt>
            <dd>{{ fmt(item.quality_report.duplicate_rows) }}</dd>
          </div>
          <div>
            <dt>已匹配字段</dt>
            <dd>{{ item.quality_report.matched_standard_fields.join('、') || '—' }}</dd>
          </div>
          <div>
            <dt>缺失字段</dt>
            <dd>{{ item.quality_report.missing_standard_fields.join('、') || '无' }}</dd>
          </div>
          <div>
            <dt>最近审核</dt>
            <dd>{{ item.reviewed_by || '—' }} {{ dateTime(item.reviewed_at) }}</dd>
          </div>
        </dl>
        <p>列名或工作表 · {{ item.columns.join('、') || '—' }}</p>
        <p class="notice">{{ item.quality_report.switch_approval_status }} · {{ item.usage_scope }}</p>
        <p class="muted">
          SHA-256 · <code>{{ item.sha256 }}</code>
        </p>
        <div v-if="session.admin" class="toolbar">
          <button
            class="primary"
            :disabled="busy || item.status === '已审核通过'"
            @click="review('approve')"
          >
            通过审核
          </button>
          <button :disabled="busy || item.status === '审核未通过'" @click="review('reject')">
            驳回
          </button>
          <button class="danger push" :disabled="busy" @click="remove">删除归档</button>
        </div>
        <p v-if="problem" class="error">{{ problem }}</p>
      </div>
    </Modal>
  </div>
</template>
