<script setup lang="ts">
import { ref } from 'vue'
import { Upload, RefreshCw } from '@lucide/vue'
import { api, ApiError, patch } from '../api'
import { dateTime, fmt, pct, size, useAction, useLoad } from '../api/view'
import { useSession } from '../stores/session'
import type { DatasetList, DatasetDetail, DatasetDeletion } from '../api/datasets'
import Feedback from '../components/Feedback.vue'
import Modal from '../components/Modal.vue'

defineOptions({ name: 'DatasetsView' })

const session = useSession()
const sourceNames: Record<string, string> = {
  教师两阶段销量: '销量预测研究',
  教师电池月报: '动力电池研究',
  上传归档: '上传归档',
}
const sourceName = (type: string) => sourceNames[type] || '历史档案'
const completeness = (rate: number | null) =>
  rate == null ? '未评估' : rate < 100 && rate > 99.999 ? '>99.999%' : pct(rate)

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
  return perform(async (signal) => {
    const result = await api<{ id: number; original_name: string; usage_note: string }>(
      '/api/datasets/upload',
      { method: 'POST', body },
    )
    if (signal.aborted) return
    if (fileInput.value) fileInput.value.value = ''
    note.value = '档案 #' + result.id + ' · ' + result.usage_note
    await Promise.all([refresh(), show(result.id)])
  })
}
function changeArchive(id: number, write: () => Promise<string>, deleting = false) {
  note.value = ''
  return perform(async (signal) => {
    try {
      const result = await write()
      if (signal.aborted) return
      if (deleting && selected.value === id) close()
      note.value = result
    } catch (err) {
      if (signal.aborted) return
      if (!(err instanceof ApiError) || ![404, 409].includes(err.status)) throw err
      if (err.status === 404 && selected.value === id) close()
      problem.value = err.message
    }
    await Promise.all([refresh(), selected.value === id && detail()])
  })
}
function review(decision: 'approve' | 'reject') {
  const archive = item.value
  if (!archive || (decision === 'approve' && !archive.verified)) return
  const { id, reviewed_at } = archive
  if (!confirm('确定' + (decision === 'approve' ? '通过' : '驳回') + '归档 #' + id + ' 的审核？')) return
  return changeArchive(id, async () => {
    const result = await patch<{ status: string; note: string }>(
      '/api/admin/datasets/' + id + '/review',
      { decision, expected_reviewed_at: reviewed_at },
    )
    return result.status + ' · ' + result.note
  })
}
function remove() {
  if (!item.value) return
  const { id, reviewed_at } = item.value
  if (!confirm('永久删除档案 #' + id + ' 和对应的上传文件？此操作无法撤销。')) return
  return changeArchive(
    id,
    async () => {
      // 未审核也必须显式发送空值，不能让通用查询构造器省略并发校验。
      const params = new URLSearchParams({ expected_reviewed_at: reviewed_at ?? '' })
      const result = await api<DatasetDeletion>(`/api/datasets/${id}?${params}`, { method: 'DELETE' })
      return result.cleanup_pending
        ? `归档 #${id} 已注销，文件待清理。请管理员查看服务日志。`
        : '已删除归档 #' + id
    },
    true,
  )
}
void refresh()
</script>

<template>
  <div class="stack">
    <section class="panel stack">
      <header class="section-head">
        <h2>归档新数据</h2>
        <RouterLink to="/research">专题研究 →</RouterLink>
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
      <p class="muted">{{ data?.note || '上传数据独立归档。' }}</p>
      <p v-if="note && !selected" class="notice" role="status">{{ note }}</p>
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
                <th>档案编号</th>
                <th>来源</th>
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
                <td>#{{ a.id }}</td>
                <td>{{ sourceName(a.source_type) }}</td>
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
          <h2 id="systemAssetsTitle">系统资产</h2>
          <small>只读 · {{ data.system_assets.length }} 份</small>
        </header>
        <div class="table-wrap" tabindex="0" role="region" aria-labelledby="systemAssetsTitle">
          <table>
            <thead>
              <tr>
                <th>数据内容</th>
                <th>来源</th>
                <th>时间范围</th>
                <th>规模</th>
                <th>状态</th>
                <th>用途</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="a in data.system_assets" :key="a.asset_key">
                <td class="wrap">{{ a.name }}</td>
                <td>{{ a.source_type }}</td>
                <td>{{ a.time_range }}</td>
                <td>{{ fmt(a.row_count) }} {{ a.unit }}</td>
                <td>
                  <span class="tag">{{ a.status }}</span>
                </td>
                <td class="wrap">{{ a.usage_scope }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>
    <Modal v-if="selected" :title="'归档 #' + selected + ' · 质量检查'" @close="close">
      <Feedback :loading="checking" :error="checkError" :on-retry="detail" />
      <p v-if="problem" id="archiveConflict" class="error" role="alert">{{ problem }}</p>
      <div v-if="item" class="stack">
        <div class="toolbar">
          <span class="tag">{{ item.status }}</span>
          <span :class="['tag', item.verified ? 'good' : 'warn']">
            {{ item.verified ? '文件校验通过' : '文件校验失败' }}
          </span>
          <small>{{ sourceName(item.source_type) }} · {{ size(item.size_bytes) }}</small>
          <small class="push">{{ item.uploader }} 上传于 {{ dateTime(item.uploaded_at) }}</small>
        </div>
        <p v-if="!item.verified" class="error" role="alert">
          {{ item.quality_report.switch_approval_status }} 暂无法评估质量或通过审核。
        </p>
        <dl class="facts">
          <div>
            <dt>
              {{
                item.verified && (item.row_count ?? 0) > item.quality_report.sample_rows_checked
                  ? '样本时间范围'
                  : '时间范围'
              }}
            </dt>
            <dd>{{ item.time_range }}</dd>
          </div>
          <div>
            <dt>{{ item.verified ? '行数 / 列数' : '登记行数 / 已记录列数' }}</dt>
            <dd>{{ fmt(item.row_count) }} / {{ fmt(item.quality_report.column_count) }}</dd>
          </div>
          <div>
            <dt>检查行数</dt>
            <dd>{{ fmt(item.quality_report.sample_rows_checked) }}</dd>
          </div>
          <div>
            <dt>非空比例</dt>
            <dd>{{ completeness(item.quality_report.non_null_rate) }}</dd>
          </div>
          <div>
            <dt>缺失单元格</dt>
            <dd>
              {{
                item.quality_report.missing_cells == null
                  ? '未评估'
                  : fmt(item.quality_report.missing_cells)
              }}
            </dd>
          </div>
          <div>
            <dt>重复行</dt>
            <dd>
              {{
                item.quality_report.duplicate_rows == null
                  ? '未评估'
                  : fmt(item.quality_report.duplicate_rows)
              }}
            </dd>
          </div>
          <div>
            <dt>已匹配字段</dt>
            <dd>{{ item.quality_report.matched_standard_fields.join('、') || '—' }}</dd>
          </div>
          <div>
            <dt>缺失字段</dt>
            <dd>
              {{
                item.quality_report.missing_standard_fields.join('、') ||
                (item.quality_report.matched_standard_fields.length ? '无' : '未评估')
              }}
            </dd>
          </div>
          <div>
            <dt>最近审核</dt>
            <dd>{{ item.reviewed_by || '—' }} {{ dateTime(item.reviewed_at) }}</dd>
          </div>
        </dl>
        <p v-if="item.verified" class="muted">
          非空比例按已检查行的全部单元格计算，空白字符按缺失统计。重复行以完整记录为准，仅计重复出现的行。普通上传档案只检查前
          10 万行。
        </p>
        <p v-if="item.verified" class="notice">
          {{ item.quality_report.switch_approval_status }} · {{ item.usage_scope }}
        </p>
        <details v-if="session.analyst">
          <summary>归档详情</summary>
          <p class="wrap">上传文件 · {{ item.original_name }} · {{ item.encoding }}</p>
          <p class="wrap">列名或工作表 · {{ item.columns.join('、') || '—' }}</p>
          <p class="wrap">
            SHA256 登记值 · <code>{{ item.sha256 }}</code>
          </p>
        </details>
        <div v-if="session.admin" class="toolbar">
          <button
            class="primary"
            :disabled="busy || !item.verified || item.status === '已审核通过'"
            @click="review('approve')"
          >
            通过审核
          </button>
          <button :disabled="busy || item.status === '审核未通过'" @click="review('reject')">
            驳回
          </button>
          <button class="danger push" :disabled="busy" @click="remove">删除归档</button>
        </div>
      </div>
    </Modal>
  </div>
</template>
