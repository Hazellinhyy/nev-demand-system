<script setup lang="ts">
import { computed, onScopeDispose, ref } from 'vue'
import { useRoute } from 'vue-router'
import { RefreshCw } from '@lucide/vue'
import { download, patch, post, query } from '../api'
import { taskTitle, monthLabel } from '../api/terms'
import { dateTime, fmt, size, useAction, useLoad } from '../api/view'
import { useSession } from '../stores/session'
import Feedback from '../components/Feedback.vue'
import Modal from '../components/Modal.vue'
import SpecCenter from '../components/SpecCenter.vue'
import History from '../components/History.vue'

import type { Task, TaskDetail, SystemStatus, UpdateSummary } from '../api/updates'

defineOptions({ name: 'UpdatesView' })

const base = '/api/update-center'
const history = useRoute().path === '/history'
const session = useSession()
const { data: d, loading, error, load } = useLoad<UpdateSummary>()
const { data: system, error: statusError, load: status } = useLoad<SystemStatus>()
const {
  data: details,
  loading: reading,
  error: detailError,
  load: detail,
  reset,
} = useLoad<TaskDetail>()
const { problem, busy, perform } = useAction()
const interval = ref(168)
const enabled = ref(false)
const selected = ref<number>()
const revision = ref(0)
const running = computed(() => d.value?.busy || d.value?.runs.some((r) => r.state === '运行中'))
const locked = computed(() => busy.value || running.value || !d.value || !!error.value)
const active = computed<Task | undefined>(() => d.value?.runs.find((r) => r.state === '运行中'))
const stoppable = computed(() => active.value && ['full', 'sweep'].includes(active.value.kind || ''))
const trigger = { manual: '手动', scheduled: '定时', retry: '重试或续跑' }
const files = [
  ['按排名对照', 'compare.csv?mode=rank'],
  ['按车系对照', 'compare.csv?mode=model'],
  ['销量修正记录', 'compare.csv?mode=release'],
  ['全部月销量', 'history.csv'],
  ['新能源月销量', 'nev-history.csv'],
  ['同月多排名核验', 'historical-groups.csv'],
  ['异常销量核验', 'high-sales.csv'],
  ['六车型逐月明细', 'six-models.csv'],
  ['已审计销量', 'audited-sales.csv'],
]
const checkStatus = () => status(base + '/system-status', true)
const task = () => detail(base + '/tasks/' + selected.value, !!details.value)
function inspect(id: number) {
  selected.value = id
  reset()
  return task()
}
function close() {
  selected.value = undefined
  reset()
}
let timer: number
let disposed = false
let generation = 0
let initialized = false
async function refresh(poll = false) {
  if (disposed) return
  const current = ++generation
  window.clearTimeout(timer)
  await load(base + '/summary', true)
  if (current !== generation || disposed) return
  if (error.value || !d.value) {
    if (running.value) timer = window.setTimeout(() => refresh(true), 3500)
    return
  }
  if (!initialized) {
    enabled.value = !!d.value.config.enabled
    interval.value = d.value.config.hours
    initialized = true
  } else if (!poll || !running.value) {
    revision.value++
  }
  const next = d.value.versions
  const prev = session.versions
  if (
    !prev ||
    prev.extended !== next.extended ||
    prev.baseline !== next.baseline ||
    prev.spec_revision !== next.spec_revision ||
    prev.approved_specs !== next.approved_specs
  ) {
    void session.updateConfig(next)
  }
  if (!history) void checkStatus()
  if (selected.value) void task()
  if (running.value) timer = window.setTimeout(() => refresh(true), 3500)
}
onScopeDispose(() => {
  disposed = true
  window.clearTimeout(timer)
})
function command(path: string) {
  return perform(async (signal) => {
    const result = await post<{ id?: number; message?: string }>(base + path)
    if (signal.aborted) return
    close()
    session.notify(result.message || '已提交任务 #' + result.id, 'success')
    await refresh()
  })
}
function run(kind: string, params: Record<string, unknown> = {}) {
  if (locked.value) return
  if (
    ['full', 'sweep', 'transfer'].includes(kind) &&
    !confirm(
      kind === 'transfer'
        ? '将已验证的历史在售记录投递至参数校验流程，确认继续？'
        : '全量联网核验可能耗时较长，运行期间可请求停止。确认启动？',
    )
  )
    return
  return command('/run/' + kind + query(params))
}
function retry(id: number, resume: boolean) {
  if (locked.value || !confirm('确定' + (resume ? '续跑' : '重试') + '任务 #' + id + '？')) return
  return command('/tasks/' + id + '/retry')
}
function stop() {
  if (!busy.value && stoppable.value && confirm('请求停止当前轮查并保留已完成记录？'))
    return command('/stop-sweep')
}
function schedule() {
  return perform(async (signal) => {
    await patch(base + '/schedule', { enabled: enabled.value, hours: interval.value })
    if (signal.aborted) return
    initialized = false
    session.notify('更新计划已保存', 'success')
    await refresh()
  })
}
function snapshot(id: number, month: string, ext: string) {
  return perform((signal) =>
    download(base + '/snapshots/' + id + '?fmt=' + ext, month + '_' + id + '.' + ext, signal),
  )
}
void refresh()
</script>

<template>
  <div class="stack">
    <Feedback :error="error" :loading="loading && !d" :on-retry="refresh" />
    <p v-if="problem" class="error">{{ problem }}</p>
    <div class="toolbar" v-if="d">
      <span v-if="running" class="spinner"></span>
      <span :class="['tag', running ? 'warn' : 'good']">{{ running ? '任务运行中' : '当前空闲' }}</span>
      <span v-if="active">{{ active.label }} · {{ active.state }}</span>
      <small v-if="running">每 3.5 秒刷新</small>
      <button class="push" :disabled="busy || loading" @click="refresh()">
        <RefreshCw :size="15" />刷新状态
      </button>
      <button v-if="stoppable" id="stopSweepBtn" class="danger" :disabled="busy" @click="stop">
        停止轮查
      </button>
    </div>
    <History
      v-if="history"
      @resume="retry($event, true)"
      :locked="locked"
      :revision="revision"
      @run="run"
    />
    <template v-else-if="d">
      <Feedback :error="statusError" :on-retry="checkStatus" />
      <template v-if="system">
        <div class="kpis">
          <div class="kpi hero">
            <small>服务状态</small><b>{{ system.api_health === 'ok' ? '正常' : '异常' }}</b
            ><span
              >最新发布数据截至
              <span id="publishedCutoff">{{ d.versions.extended || '暂无数据' }}</span></span
            >
          </div>
          <div class="kpi">
            <small
              >SQLite {{ system.sqlite_version }} ·
              {{ system.sqlite_connected ? '已连接' : '连接失败' }}</small
            ><b>{{ size(system.db_file_size_bytes) }}</b
            ><span>数据库结构 {{ system.schema_version }}</span>
          </div>
          <div class="kpi">
            <small>剩余磁盘空间</small><b>{{ size(system.disk_free_bytes) }}</b
            ><span>{{ system.scheduler.enabled ? '已启用定时更新' : '定时更新已关闭' }}</span>
          </div>
          <div class="kpi">
            <small>可见备份</small><b>{{ system.backup_count }} 份</b
            ><span>{{ system.latest_backup || '尚无备份' }}</span>
          </div>
        </div>
        <details v-if="system.recent_errors.length" class="panel">
          <summary>最近异常 · {{ system.recent_errors.length }} 项</summary>
          <p v-for="r in system.recent_errors" :key="r.id">
            <button class="link" @click="inspect(r.id)">#{{ r.id }} {{ r.label }}</button>
            {{ r.error_detail || r.message }}
          </p>
        </details>
      </template>
      <div class="grid-2">
        <section class="panel stack">
          <header class="section-head">
            <h2>数据采集</h2>
            <span class="tag">待采 {{ d.next_capture || '—' }}</span>
          </header>
          <div class="toolbar">
            <button id="bothBtn" class="primary" :disabled="locked" @click="run('both')">
              更新销量与参数
            </button>
            <button id="verifyBtn" :disabled="locked" @click="run('verify')">复核来源</button>
            <button id="nextBtn" :disabled="locked" @click="run('next')">仅补采销量</button>
          </div>
          <p class="muted">
            <a :href="d.source" target="_blank" rel="noopener">鸥维数据销量榜</a> · 汽车之家配置 ·
            {{ d.policy }}
          </p>
        </section>
        <section class="panel stack">
          <header class="section-head">
            <h2>定时更新</h2>
            <span class="tag">{{ d.config.enabled ? '已启用' : '未启用' }}</span>
          </header>
          <form class="toolbar" @submit.prevent="schedule">
            <label><input type="checkbox" id="scheduleEnabled" v-model="enabled" />启用</label>
            <label
              >周期（小时）
              <input
                type="number"
                v-model="interval"
                id="hours"
                min="24"
                max="8760"
                required
                style="width: 110px"
              />
            </label>
            <button id="saveScheduleBtn" :disabled="busy">保存计划</button>
          </form>
          <small
            >下次执行 {{ dateTime(d.config.next_run_iso) }} · 最近状态
            {{ d.config.last_task_state || '—' }}</small
          >
        </section>
      </div>
    </template>
    <section class="panel" v-if="d">
      <header class="section-head">
        <h2>任务记录</h2>
        <small>最近 {{ d.runs.length }} 项</small>
      </header>
      <Feedback :empty="!d.runs.length" />
      <div v-if="d.runs.length" class="table-wrap" style="max-height: 375px">
        <table>
          <thead>
            <tr>
              <th>任务</th>
              <th>状态</th>
              <th>进度与结果</th>
              <th>发起人</th>
              <th>开始时间</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="r in d.runs" :key="r.id">
              <td>
                #{{ r.id }} · {{ r.label || taskTitle(r.kind)
                }}<small v-if="r.parent_task_id"> · 原任务 #{{ r.parent_task_id }}</small>
              </td>
              <td>
                <span :class="['tag', r.error_detail ? 'bad' : r.state === '运行中' ? 'warn' : '']">{{
                  r.state
                }}</span>
              </td>
              <td class="wrap">
                {{ r.progress_step }}
                {{ r.message !== r.progress_step ? r.message || r.result_summary : '' }}
              </td>
              <td>{{ r.actor }}</td>
              <td>{{ dateTime(r.started) }}</td>
              <td>
                <div class="toolbar">
                  <button @click="inspect(r.id)">详情</button>
                  <button
                    v-if="r.can_retry || r.can_resume"
                    :disabled="locked"
                    @click="retry(r.id, r.can_resume)"
                  >
                    {{ r.can_resume ? '续跑' : '重试' }}
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
    <template v-if="!history && d">
      <section class="panel stack">
        <header class="section-head">
          <h2>销量快照与来源核验</h2>
          <small>{{ d.snapshots.length }} 份快照</small>
        </header>
        <p class="notice">{{ d.gate_reason || d.gate?.reason || '等待核验' }}</p>
        <dl class="facts">
          <div>
            <dt>
              {{ d.october?.month ? monthLabel(d.october.month) : '对照月份' }}样本 ·
              {{ d.october?.pass ? '齐全' : '待确认' }}
            </dt>
            <dd>{{ fmt(d.october?.rows) }} 行 / {{ fmt(d.october?.pages) }} 页</dd>
          </div>
          <div>
            <dt>{{ d.may?.month ? monthLabel(d.may.month) : '对照月份' }}车系相符</dt>
            <dd>{{ fmt(d.may?.model_exact) }}</dd>
          </div>
          <div>
            <dt>{{ d.may?.month ? monthLabel(d.may.month) : '对照月份' }}销量相符</dt>
            <dd>{{ fmt(d.may?.reconciled_match) }}</dd>
          </div>
        </dl>
        <div class="table-wrap" v-if="d.snapshots.length">
          <table>
            <thead>
              <tr>
                <th>月份</th>
                <th>状态</th>
                <th>行数</th>
                <th>核验说明</th>
                <th>采集时间</th>
                <th>下载</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="s in d.snapshots" :key="s.id">
                <td>{{ s.month }}</td>
                <td>{{ s.state }}</td>
                <td>{{ fmt(s.rows) }}</td>
                <td class="wrap">{{ s.note || '—' }}</td>
                <td>{{ dateTime(s.created) }}</td>
                <td>
                  <div class="toolbar">
                    <button
                      v-for="ext in ['csv', 'json']"
                      :key="ext"
                      :disabled="busy"
                      @click="snapshot(s.id, s.month, ext)"
                    >
                      {{ ext.toUpperCase() }}
                    </button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <details>
          <summary>下载销量与核验明细 · CSV</summary>
          <div class="toolbar">
            <button
              v-for="[name, path] in files"
              :key="path"
              :disabled="busy"
              @click="perform((signal) => download(base + '/' + path, name + '.csv', signal))"
            >
              {{ name }}
            </button>
          </div>
        </details>
      </section>
      <SpecCenter
        :stats="d.parameters"
        :autohome="d.autohome"
        :locked="locked"
        :revision="revision"
        @run="run"
      />
    </template>
    <Modal
      v-if="selected"
      :title="'任务 #' + selected + ' · ' + (details?.task.label || '运行详情')"
      @close="close"
    >
      <Feedback :loading="reading && !details" :error="detailError" :on-retry="task" />
      <div v-if="details" class="stack">
        <dl class="facts">
          <div>
            <dt>进度</dt>
            <dd>{{ details.task.state }} · {{ details.task.progress_step }}</dd>
          </div>
          <div>
            <dt>来源 / 发起人</dt>
            <dd>{{ details.task.source }} / {{ details.task.actor }}</dd>
          </div>
          <div v-if="details.task.trigger_source">
            <dt>触发方式</dt>
            <dd>{{ trigger[details.task.trigger_source] }}</dd>
          </div>
          <div v-if="details.task.parent_task_id">
            <dt>原任务</dt>
            <dd>
              <button class="link" @click="inspect(details.task.parent_task_id)">
                任务 #{{ details.task.parent_task_id }}
              </button>
            </dd>
          </div>
          <div v-if="details.task.params">
            <dt>创建参数</dt>
            <dd>
              {{ taskTitle(details.task.params.kind) }}
              <span v-if="details.task.params.sid"> · 车系 {{ details.task.params.sid }}</span>
              <span v-if="details.task.params.limit != null">
                · 上限 {{ fmt(details.task.params.limit) }}</span
              >
            </dd>
          </div>
          <div>
            <dt>影响范围</dt>
            <dd>{{ details.task.impact_scope }}</dd>
          </div>
          <div>
            <dt>开始时间</dt>
            <dd>{{ dateTime(details.task.started) }}</dd>
          </div>
          <div>
            <dt>完成时间</dt>
            <dd>{{ dateTime(details.task.finished) }}</dd>
          </div>
          <div>
            <dt>网页请求重试</dt>
            <dd>{{ fmt(details.retry_attempts_logged) }} 次</dd>
          </div>
          <div>
            <dt>用户重新发起</dt>
            <dd>{{ fmt(details.retry_count) }} 次</dd>
          </div>
        </dl>
        <p>{{ details.task.result_summary || details.task.message }}</p>
        <p v-if="details.task.error_detail" class="error">{{ details.task.error_detail }}</p>
        <p v-if="details.task.snapshot_link_status === 'legacy_unknown'" class="notice">
          历史记录未建立关联。
        </p>
        <p
          v-if="!details.task.params && !details.task.can_retry && !details.task.can_resume"
          class="notice"
        >
          原任务未记录完整参数，如需重新发起请重新选择参数。
        </p>
        <details v-if="details.task.targets?.length">
          <summary>
            原定目标 {{ fmt(details.task.targets.length) }} 个 · 已完成
            {{ fmt(details.task.completed.length) }} 个
          </summary>
          <p>目标编号 {{ details.task.targets.join('、') }}</p>
          <p>已完成编号 {{ details.task.completed.join('、') || '—' }}</p>
        </details>
        <p v-for="page in details.related_spec_pages" :key="'spec-' + page.id">
          关联参数页 #{{ page.id }} · {{ page.sid }} {{ page.name }} · {{ page.status }} ·
          {{ fmt(page.n) }} 条
        </p>
        <p v-for="s in details.related_snapshots" :key="s.id">
          关联快照 #{{ s.id }} · {{ s.month }} · {{ s.state }} · {{ fmt(s.row_count) }} 行 · {{ s.note }}
        </p>
        <details v-if="details.retry_logs.length">
          <summary>重试详情</summary>
          <pre>{{ JSON.stringify(details.retry_logs, null, 2) }}</pre>
        </details>
        <div class="toolbar">
          <button
            v-if="
              details.task.can_resume
                ? details.supported_actions.includes('resume')
                : details.task.can_retry && details.supported_actions.includes('retry')
            "
            :disabled="locked"
            @click="retry(details.task.id, details.task.can_resume)"
          >
            {{ details.task.can_resume ? '续跑' : '重试' }}
          </button>
          <button
            v-if="stoppable && selected === active?.id && details.supported_actions.includes('stop')"
            class="danger"
            :disabled="busy"
            @click="stop"
          >
            停止轮查
          </button>
        </div>
        <p v-if="problem" class="error">{{ problem }}</p>
      </div>
    </Modal>
  </div>
</template>
