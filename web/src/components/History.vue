<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { download, request } from '../api'
import { dateTime, fmt, useAction, useLoad } from '../api/view'
import type { HistorySummary } from '../api/updates'
import Feedback from './Feedback.vue'
import Modal from './Modal.vue'

defineOptions({ name: 'HistoryReview' })

const props = defineProps<{ locked: boolean; revision: number }>()
const emit = defineEmits<{ run: [kind: string]; resume: [taskId: number] }>()
const base = '/api/update-center/history'
const { data, loading, error, load } = useLoad<HistorySummary>()
const { busy, problem, perform } = useAction()
const {
  data: html,
  loading: opening,
  error: previewError,
  load: fetchPreview,
  reset,
} = useLoad<string>()
const opened = ref(false)
const facts = computed(() => data.value?.data)
const refresh = () => load(base)
const save = (path: string, name: string) => perform((signal) => download(base + path, name, signal))
const evidenceNames: Record<string, string> = {
  '对照源_按教师行序.csv': '原始行序与核验来源对照',
  '实采参数_教师列.csv': '实采配置与原始字段对照',
  '历史存档_教师列.csv': '历史存档与原始字段对照',
  '分阶段覆盖率.json': '配置来源覆盖率',
  '汽车之家_清洗主表.csv': '核验后配置',
}
function evidenceTitle(filename: string) {
  return evidenceNames[filename] ?? filename.replace(/\.(csv|json)$/i, '')
}
function preview() {
  opened.value = true
  return fetchPreview(async (signal) => (await request(base + '/file/-1', { signal })).text())
}
function openWindow() {
  if (!html.value) return
  const popup = window.open('about:blank', '_blank')
  if (!popup) {
    problem.value = '浏览器未允许打开新窗口'
    return
  }
  popup.opener = null
  popup.document.title = '历史数据核验'
  const frame = popup.document.createElement('iframe')
  frame.title = '核验报告预览'
  frame.setAttribute('sandbox', 'allow-scripts')
  frame.style.cssText = 'position:fixed;inset:0;width:100%;height:100%;border:0'
  frame.srcdoc = html.value
  popup.document.body.append(frame)
}
watch(() => props.revision, refresh, { immediate: true })

function closePreview() {
  opened.value = false
  reset()
}
</script>

<template>
  <Feedback :loading="loading" :error="error" :on-retry="refresh" />
  <template v-if="data && facts">
    <div class="kpis">
      <div class="kpi hero">
        <small>全目录车系</small><b>{{ fmt(facts.series) }}</b
        ><span>已访问 {{ fmt(facts.touched) }} 个</span>
      </div>
      <div class="kpi">
        <small>车型目录编号</small><b>{{ fmt(facts.directory_ids) }}</b
        ><span>实采配置 {{ fmt(facts.configs) }} 款</span>
      </div>
      <div class="kpi">
        <small>原始配置记录</small><b>{{ fmt(facts.teacher) }} 行</b
        ><span>已核验 {{ fmt(facts.verified) }} 行</span>
      </div>
      <div class="kpi">
        <small>核验后配置</small><b>{{ fmt(facts.clean?.rows) }} 款</b
        ><span
          >{{ fmt(facts.clean?.columns) }} 列 · {{ fmt(facts.clean?.metrics?.cells) }} 个有效单元格</span
        >
      </div>
    </div>
    <section class="panel stack">
      <header class="section-head">
        <h2>{{ data.bundled ? '基准数据集' : '最近核验结果' }} · 年款覆盖</h2>
        <small>{{ dateTime(facts.computed) }}</small>
      </header>
      <dl class="facts">
        <div v-for="(n, k) in facts.coverage" :key="k">
          <dt>{{ k }}</dt>
          <dd>{{ fmt(n) }} 行</dd>
        </div>
      </dl>
      <details>
        <summary>配置版本校验信息</summary>
        <p class="muted">
          SHA-256 · <code>{{ facts.clean?.sha256 || '未记录' }}</code>
        </p>
      </details>
      <div class="toolbar">
        <button
          id="runHistoryBtn"
          class="primary"
          :disabled="locked"
          @click="data.resume_task_id ? emit('resume', data.resume_task_id) : emit('run', 'full')"
        >
          {{ data.resume_task_id ? '从断点继续核验' : '全目录联网核验' }}
        </button>
        <button id="transferHistoryBtn" :disabled="locked" @click="emit('run', 'transfer')">
          提交在售配置
        </button>
        <RouterLink to="/updates" class="push">数据采集任务 →</RouterLink>
      </div>
      <p class="muted">历史年款用于对照。仅提交符合条件的在售记录，需通过参数校验后方可入库。</p>
    </section>
    <section class="panel stack">
      <header class="section-head">
        <h2>核验报告与证据</h2>
        <div class="toolbar">
          <button id="openHistoryReportBtn" @click="preview">预览报告</button>
          <button :disabled="busy" @click="save('/file/-1', '历史数据核验.html')">下载报告</button>
          <button :disabled="busy" @click="save('/clean', '汽车之家_核验配置.csv')">下载核验配置</button>
        </div>
      </header>
      <p v-if="problem" class="error">{{ problem }}</p>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>证据内容</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(f, i) in data.files" :key="f">
              <td class="wrap">{{ evidenceTitle(f) }}</td>
              <td><button :disabled="busy" @click="save('/file/' + i, f)">下载文件</button></td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
    <Modal v-if="opened" title="历史数据核验" @close="closePreview">
      <Feedback :loading="opening" :error="previewError" :on-retry="preview" />
      <button v-if="html" @click="openWindow">新窗口打开</button>
      <p v-if="problem" class="error">{{ problem }}</p>
      <!-- 随包报告自带离线搜索和字段解压脚本。隔离来源，禁止访问父页及凭据。 -->
      <iframe
        v-if="html"
        title="核验报告预览"
        :srcdoc="html"
        sandbox="allow-scripts"
        style="width: 100%; height: 66vh; border: none"
      ></iframe>
    </Modal>
  </template>
</template>
