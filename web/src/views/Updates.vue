<script setup lang="ts">
import { computed, onScopeDispose, ref } from 'vue'
import { useRoute } from 'vue-router'
import { RefreshCw } from '@lucide/vue'
import { api, ApiError, download, patch, post, query } from '../api'
import { taskTitle, monthLabel } from '../api/terms'
import { dateTime, fmt, size, useAction, useLoad } from '../api/view'
import { samePublication, useSession } from '../stores/session'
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
const mode = ref<UpdateSummary['config']['update_mode']>('auto')
const packageFile = ref<HTMLInputElement>()
const staged = ref('')
const verified = ref<{ id: number; status: string; message: string; sha256?: string; sales?: number }>()
function captureChannel(item: UpdateSummary['snapshots'][number]) {
  if (item.origin === '随包实测') return '预置快照'
  if (item.origin?.startsWith('离线包 · 外部目录 · ')) return '外部月包'
  if (item.origin?.startsWith('离线包 · ')) return '离线导入'
  return item.task_id ? '联网采集' : '历史快照'
}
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
type Schedule = Pick<UpdateSummary['config'], 'enabled' | 'hours' | 'update_mode' | 'schedule_version'>
const saved = ref<Schedule>()
const planProblem = ref('')
const planDirty = computed(
  () =>
    !!saved.value &&
    (saved.value.enabled !== enabled.value ||
      saved.value.hours !== interval.value ||
      saved.value.update_mode !== mode.value),
)
const conflict = computed(
  () => !!saved.value && !!d.value && saved.value.schedule_version !== d.value.config.schedule_version,
)
const modeLabel = { auto: '自动', online: '仅联网', offline: '仅离线' }
function useSavedPlan(plan: Schedule) {
  enabled.value = plan.enabled
  interval.value = plan.hours
  mode.value = plan.update_mode
  saved.value = plan
  planProblem.value = ''
}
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
  if (saved.value && (!poll || !running.value)) revision.value++
  // 其他管理员的修改不能覆盖未提交的草稿，也不能给旧草稿换上新版本号。
  if (!saved.value || !planDirty.value) useSavedPlan(d.value.config)
  const next = d.value.versions
  const prev = session.versions
  if (!samePublication(prev, next)) {
    void session.updateConfig(next)
  }
  if (!history) void checkStatus()
  if (selected.value) void task()
  if (running.value) timer = window.setTimeout(() => refresh(true), 3500)
  else if (!history && d.value.config.enabled && d.value.config.update_mode !== 'online')
    timer = window.setTimeout(() => refresh(true), 30000)
}
onScopeDispose(() => {
  disposed = true
  window.clearTimeout(timer)
})
function command(path: string) {
  return perform(async (signal) => {
    const result = await post<{ id?: number; message?: string }>(base + path)
    if (signal.aborted) return
    if (!result?.message && (!result?.id || !Number.isSafeInteger(result.id) || result.id < 1))
      throw new Error('未收到有效的任务编号，请刷新任务记录核对。')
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
  const taskId = active.value?.id
  if (!busy.value && stoppable.value && taskId && confirm(`请求停止任务 #${taskId} 并保留已完成记录？`))
    return command('/stop-sweep' + query({ task_id: taskId }))
}
function schedule() {
  const previous = saved.value
  if (!previous || conflict.value || error.value) return
  return perform(async (signal) => {
    planProblem.value = ''
    try {
      const next = await patch<Schedule>(base + '/schedule', {
        enabled: enabled.value,
        hours: interval.value,
        update_mode: mode.value,
        schedule_version: previous.schedule_version,
      })
      if (signal.aborted) return
      if (
        next.schedule_version !== previous.schedule_version + 1 ||
        next.enabled !== enabled.value ||
        next.hours !== interval.value ||
        next.update_mode !== mode.value
      )
        throw new Error('未能核对服务器保存的计划，请刷新状态检查。')
      useSavedPlan(next)
      session.notify('更新计划已保存', 'success')
      await refresh()
    } catch (e) {
      if (signal.aborted) return
      if (!(e instanceof ApiError && e.status === 409)) throw e
      await refresh()
      if (!conflict.value) planProblem.value = e.message
    }
  })
}
function upload() {
  staged.value = ''
  return perform(async (signal) => {
    const file = packageFile.value?.files?.[0]
    if (!file || file.size > 8 * 1024 * 1024) throw new Error('请选择 8 MiB 以内的整月离线包。')
    const body = new FormData()
    body.append('file', file)
    const result = await api<{ month: string; created: boolean; row_count: number }>(
      base + '/offline-packages',
      { method: 'POST', body, signal },
    )
    if (signal.aborted) return
    staged.value =
      result.month +
      ' · ' +
      fmt(result.row_count) +
      ' 行 · ' +
      (result.created ? '已暂存，等待离线更新' : '该文件已经暂存')
    if (packageFile.value) packageFile.value.value = ''
    await refresh()
  })
}
function verify(id: number) {
  verified.value = undefined
  return perform(async (signal) => {
    const result = await api<{ status: string; message: string; sha256?: string; sales?: number }>(
      base + '/snapshots/' + id + '/verify',
      { signal },
    )
    if (!signal.aborted) verified.value = { ...result, id }
  })
}
function snapshot(id: number, month: string, ext: string) {
  return perform((signal) =>
    download(
      base + '/snapshots/' + id + '?fmt=' + ext,
      ext === 'package' ? month + '.nev-sales.json' : month + '_' + id + '.' + ext,
      signal,
    ),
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
            <label
              >更新方式<select v-model="mode" id="updateMode" :disabled="busy">
                <option value="auto">自动 · 到件导入和定期联网</option>
                <option value="offline">仅离线 · 销量包</option>
                <option value="online">仅联网 · 销量与配置</option>
              </select></label
            >
            <label
              ><input
                type="checkbox"
                id="scheduleEnabled"
                v-model="enabled"
                :disabled="busy"
              />启用</label
            >
            <label
              >周期（小时）
              <input
                type="number"
                v-model="interval"
                id="hours"
                :disabled="busy"
                min="24"
                max="8760"
                required
                style="width: 110px"
              />
            </label>
            <button id="saveScheduleBtn" :disabled="busy || !!error || conflict">保存计划</button>
          </form>
          <div v-if="conflict" id="scheduleConflict" role="alert" class="stack notice">
            <strong>更新计划已被修改，当前草稿尚未保存。</strong>
            <span
              >服务器设置 · {{ d.config.enabled ? '已启用' : '未启用' }} ·
              {{ modeLabel[d.config.update_mode] }} · {{ d.config.hours }} 小时</span
            >
            <button type="button" :disabled="busy || !!error" @click="useSavedPlan(d.config)">
              载入最新计划并放弃草稿
            </button>
          </div>
          <p v-else-if="planProblem" class="error" role="alert">{{ planProblem }}</p>
          <small v-else-if="planDirty" role="status">有尚未保存的修改</small>
          <small
            >启用自动或仅离线后，每分钟检查一次新包。需要完全断网时请选择仅离线。停服期间暂停，重启后补查。</small
          >
          <small
            >下次定期执行 {{ d.config.enabled ? dateTime(d.config.next_run_iso) : '未启用' }} ·
            最近任务（含手动） {{ d.config.last_task_state || '—' }}</small
          >
        </section>
      </div>
      <details v-if="d.offline" id="offlineInbox" class="panel">
        <summary>
          离线销量包 ·
          {{
            d.offline.file_count == null ? '—' : d.offline.file_count + (d.offline.feed?.file_count ?? 0)
          }}
          份
        </summary>
        <p v-if="d.offline.error" class="error">{{ d.offline.error }}</p>
        <div v-else class="stack">
          <p>
            仅接收可信设备导出的 .nev-sales.json
            月包。摘要可检查文件完整性，不能证明发送者身份。复制时先用 .part
            后缀，完成后再改名。无新包时保留当前版本。
          </p>
          <strong>本机收件目录 · {{ fmt(d.offline.file_count) }} 份</strong>
          <code style="overflow-wrap: anywhere">{{ d.offline.directory }}</code>
          <template v-if="d.offline.feed">
            <strong>外部月包目录 · 只读 · {{ fmt(d.offline.feed.file_count) }} 份</strong>
            <code style="overflow-wrap: anywhere">{{ d.offline.feed.directory }}</code>
            <p
              v-if="d.offline.feed.message"
              :class="d.offline.feed.state === 'error' ? 'error' : 'notice'"
            >
              {{ d.offline.feed.message }}
            </p>
            <details v-if="d.offline.feed.files.length">
              <summary>查看外部文件</summary>
              <p style="overflow-wrap: anywhere" v-for="f in d.offline.feed.files" :key="f">{{ f }}</p>
            </details>
          </template>
          <small v-else
            >可在启动服务前将 NEV_SALES_FEED_DIR
            设为可信移动存储或本地同步目录的绝对路径。服务仅从该目录读取月包。</small
          >
          <p class="note">
            本机与外部月包合并核验，遇到缺月或冲突会整批暂停。文件数量含已入库的重复包，实际发布情况请查看任务记录。
          </p>
          <form class="toolbar" @submit.prevent="upload">
            <input
              type="file"
              ref="packageFile"
              id="packageFile"
              aria-label="选择销量包"
              accept=".json"
              required
              style="max-width: 100%"
              @change="staged = ''"
            />
            <button :disabled="locked">校验并暂存</button>
            <button class="primary" type="button" :disabled="locked" @click="run('offline')">
              立即离线更新
            </button>
          </form>
          <p id="stagedResult" v-if="staged">{{ staged }}</p>
          <details v-if="d.offline.files?.length">
            <summary>查看本机文件</summary>
            <p style="overflow-wrap: anywhere" v-for="f in d.offline.files" :key="f">{{ f }}</p>
          </details>
        </div>
      </details>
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
        <p class="muted">
          原始采集时间取自采集设备，记录时间为快照写入本机的时间，均按北京时间显示。复核不改写入库状态。空榜或中断采集仅提供原始
          JSON，不计入销量。
        </p>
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
                <th>月份与来源</th>
                <th>状态</th>
                <th>行数</th>
                <th>核验说明</th>
                <th>原始采集完成时间<br />本机记录时间</th>
                <th>下载</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="s in d.snapshots" :key="s.id" :data-snapshot="s.month">
                <td>
                  {{ s.month }} · {{ captureChannel(s) }}
                  <br />
                  <small>快照 #{{ s.id }}</small>
                  <button v-if="s.task_id" class="link" @click="inspect(s.task_id)">
                    任务 #{{ s.task_id }}
                  </button>
                </td>
                <td>{{ s.state }}</td>
                <td>{{ fmt(s.rows) }}</td>
                <td class="wrap">{{ s.error || s.note || '—' }}</td>
                <td>
                  {{ dateTime(s.observed_at) }}<br /><small>{{ dateTime(s.created) }}</small>
                </td>
                <td>
                  <div class="toolbar">
                    <button
                      v-for="ext in s.complete ? ['csv', 'json'] : ['json']"
                      :key="ext"
                      :disabled="busy"
                      @click="snapshot(s.id, s.month, ext)"
                    >
                      {{ ext.toUpperCase() }}
                    </button>
                    <button :disabled="busy" @click="verify(s.id)">复核快照</button>
                    <button
                      v-if="s.complete && s.state === '已入库' && s.month >= '2026-06'"
                      :disabled="busy"
                      @click="snapshot(s.id, s.month, 'package')"
                    >
                      下载离线包
                    </button>
                  </div>
                  <p
                    v-if="verified?.id === s.id"
                    class="wrap"
                    :class="{ error: verified.status === 'failed' }"
                    style="max-width: 25em; overflow-wrap: anywhere"
                  >
                    {{ verified.message }}
                    <span v-if="verified.sales != null">全榜 {{ fmt(verified.sales) }} 辆</span>
                    {{ verified.sha256 }}
                  </p>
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
              <span
                v-if="
                  ['specs', 'both'].includes(details.task.params.kind) &&
                  details.task.params.limit != null
                "
              >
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
          <small
            v-if="s.origin?.startsWith('离线包 · ') && /[a-f0-9]{64}$/.test(s.origin)"
            style="display: block; overflow-wrap: anywhere"
          >
            来源及传输文件 SHA256 · {{ s.origin }}
          </small>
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
