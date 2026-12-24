<script setup lang="ts">
import { reactive, watch } from 'vue'
import { RefreshCw, RotateCcw, Search, History, Check, CircleAlert } from '@lucide/vue'
import { dateTime, fmt } from '../api/view'
import { useAdminPage, type AuditList } from '../api/users'
import Feedback from './Feedback.vue'
import AdminPagination from './AdminPagination.vue'

const props = defineProps<{ targetId?: number; active?: boolean }>()
const actions: Record<string, string> = {
  'user.register': '自主注册',
  'user.init_admin': '本机初始化管理员',
  'user.create': '创建用户',
  'user.role': '修改角色',
  'user.disable': '停用账号',
  'user.enable': '恢复账号',
  'user.change_password': '本人修改密码',
  'user.update': '更新账号（历史）',
  'experiment.save': '保存实验',
  'experiment.rerun': '重跑实验',
  'experiment.publish': '发布实验',
  'experiment.unpublish': '撤回实验',
  'dataset.upload': '上传数据集',
  'dataset.review': '审核数据集',
  'dataset.delete': '删除数据集',
  'research.sync': '同步研究数据',
  'research.fetch': '补采研究数据',
  'update_center.schedule': '设置更新计划',
  'update_center.stop_sweep': '停止补采',
}
const results: Record<string, string> = {
  success: '成功',
  failed: '失败',
  updated: '已更新',
  saved: '已保存',
  published: '已发布',
  private: '私有',
  deleted: '已删除',
  running: '运行中',
  completed: '已完成',
  stopping: '停止中',
  已审核通过: '已审核通过',
  审核未通过: '审核未通过',
}
const empty = { actor: '', target: '', action: '', customAction: '', result: '', start: '', end: '' }
const filters = reactive({ ...empty })
const { data, loading, error, total, page, pageSize, refresh, go } = useAdminPage<AuditList>(
  '/api/admin/audit-logs',
  () =>
    props.targetId
      ? { target_id: props.targetId }
      : {
          actor: filters.actor.trim(),
          target: filters.target.trim(),
          action: filters.action === 'other' ? filters.customAction.trim() : filters.action,
          result: filters.result,
          start: filters.start && filters.start + ':00+08:00',
          end: filters.end && filters.end + ':59.999999+08:00',
        },
  props.targetId ? 10 : 20,
)
watch(
  () => props.active,
  (visible) => {
    if (visible) void refresh()
  },
)
</script>

<template>
  <section class="stack audit" :class="{ panel: !targetId, recent: !!targetId }">
    <header class="section-head">
      <h2>
        <History v-if="targetId" :size="16" /> {{ targetId ? '以该账号为对象的近期操作' : '操作审计' }}
      </h2>
      <button v-if="!targetId" :disabled="loading" @click="refresh"><RefreshCw :size="15" />刷新</button>
    </header>
    <form v-if="!targetId" class="audit-filters" @submit.prevent="refresh">
      <label
        >操作者<input
          id="auditActor"
          v-model="filters.actor"
          placeholder="执行操作的用户名"
          type="search"
      /></label>
      <label
        >目标账号<input
          id="auditTarget"
          v-model="filters.target"
          placeholder="被修改的用户名"
          type="search"
      /></label>
      <label
        >事件
        <select id="auditAction" v-model="filters.action">
          <option value="">全部事件</option>
          <option v-for="(name, code) in actions" :key="code" :value="code">{{ name }}</option>
          <option value="other">其他事件代码</option>
        </select>
      </label>
      <label v-if="filters.action === 'other'"
        >事件代码<input v-model="filters.customAction" placeholder="输入完整事件代码"
      /></label>
      <label
        >结果
        <select id="auditResult" v-model="filters.result">
          <option value="">全部结果</option>
          <option v-for="(name, code) in results" :key="code" :value="code">{{ name }}</option>
        </select>
      </label>
      <label
        >开始时间（北京时间）<input
          id="auditStart"
          v-model="filters.start"
          type="datetime-local"
          :max="filters.end"
      /></label>
      <label
        >结束时间（含该分钟）<input
          id="auditEnd"
          v-model="filters.end"
          type="datetime-local"
          :min="filters.start"
      /></label>
      <div class="toolbar">
        <button type="submit" class="primary"><Search :size="15" /> 查询</button>
        <button type="button" class="link" @click="Object.assign(filters, empty)">
          <RotateCcw :size="14" /> 重置
        </button>
      </div>
    </form>
    <small v-if="data" aria-live="polite"
      >共命中 <b>{{ fmt(total) }}</b> 条 · {{ targetId ? '最近' : '本页' }}
      {{ data.items.length }} 条</small
    >
    <Feedback :loading="loading" :error="error" :empty="!data?.items.length" :on-retry="refresh" />
    <div class="table-wrap" v-if="data?.items.length">
      <table>
        <thead>
          <tr>
            <th>时间（北京时间）</th>
            <th>操作者</th>
            <th>事件</th>
            <th v-if="!targetId">目标账号 / 对象</th>
            <th>结果</th>
            <th>详情</th>
          </tr>
        </thead>
        <tbody :id="targetId ? 'recentAuditRows' : 'auditRows'">
          <tr v-for="r in data.items" :key="r.id">
            <td class="date">
              <time :datetime="r.created_at">{{ dateTime(r.created_at) }}</time>
            </td>
            <td class="actor" data-label="操作者">{{ r.actor_username }}</td>
            <td class="event" :title="r.action">{{ actions[r.action] || r.action }}</td>
            <td v-if="!targetId" class="target" data-label="目标">
              {{ r.target_username || r.target_type }} · {{ r.target_id }}
            </td>
            <td class="result">
              <span :class="{ success: r.result === 'success', failed: r.result === 'failed' }">
                <Check v-if="r.result === 'success'" :size="13" />
                <CircleAlert v-else-if="r.result === 'failed'" :size="13" />
                {{ results[r.result] || r.result }}
              </span>
            </td>
            <td class="wrap">{{ r.detail || '—' }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <AdminPagination
      v-if="!targetId && data"
      v-model:page-size="pageSize"
      :page="page"
      :total="total"
      :disabled="loading"
      @go="go"
    />
  </section>
</template>

<style scoped>
.audit-filters {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  align-items: end;
  gap: 12px 14px;
}
.audit-filters label {
  font-size: 12px;
  color: var(--muted);
}
.audit-filters input {
  width: 100%;
}
.audit-filters .toolbar {
  flex-wrap: nowrap;
}
.audit small b,
.event {
  font-weight: 600;
  color: var(--ink);
}
.audit .table-wrap {
  margin-top: -6px;
}
.audit .date,
.audit .wrap {
  font-size: 12px;
  color: var(--muted);
}
.result span {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
}
.success {
  color: #0b756d;
}
.failed {
  color: var(--danger);
}
.recent {
  gap: 7px;
}
.recent h2 {
  font-size: 15px;
  display: flex;
  align-items: center;
  gap: 7px;
}
.recent h2 svg {
  color: #0b756d;
}
.audit.recent .table-wrap {
  margin-top: 6px;
}
.recent .table-wrap,
.recent table,
.recent tbody {
  display: block;
  border: 0;
  border-radius: 0;
  max-height: none;
}
.recent thead {
  position: absolute;
  clip-path: inset(50%);
}
.recent tr {
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 3px 12px;
  padding: 0 0 18px 18px;
  margin-left: 6px;
  border-left: 1px solid var(--line);
  position: relative;
}
.recent tr:before {
  content: '';
  position: absolute;
  left: -4px;
  top: 6px;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #0b756d;
  box-shadow: 0 0 0 3px white;
}
.recent tr:last-child {
  border-color: transparent;
}
.recent td {
  border-top: none;
  padding: 0;
  white-space: normal;
  overflow-wrap: anywhere;
}
.recent .event,
.recent .result {
  order: -1;
}
.recent .actor,
.recent .wrap {
  grid-column: 1/-1;
}
.recent .actor,
.recent .date {
  color: var(--muted);
  font-size: 12px;
}
.recent .actor:before {
  content: attr(data-label) ' · ';
}
@media (max-width: 1160px) {
  .audit-filters {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
@media (max-width: 740px) {
  .audit-filters {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 9px;
  }
  .audit-filters input {
    padding-inline: 7px;
  }
  .audit-filters .toolbar {
    grid-column: 1/-1;
  }
  .audit:not(.recent) .table-wrap,
  .audit:not(.recent) table,
  .audit:not(.recent) tbody {
    display: block;
    max-height: none;
    border: none;
    border-radius: 0;
  }
  .audit:not(.recent) thead {
    position: absolute;
    clip-path: inset(50%);
  }
  .audit:not(.recent) tr {
    display: grid;
    grid-template-columns: 1fr auto;
    align-items: center;
    gap: 4px;
    border-top: 1px solid var(--line);
    padding: 13px 0;
  }
  .audit:not(.recent) td {
    border: 0;
    padding: 0;
    white-space: normal;
    overflow-wrap: anywhere;
    grid-column: 1/-1;
  }
  .audit:not(.recent) td.event,
  .audit:not(.recent) td.result {
    order: -1;
    grid-column: auto;
  }
  .audit:not(.recent) td[data-label]:before {
    content: attr(data-label) ' · ';
    color: var(--muted);
  }
}
@media (max-width: 500px) {
  .audit-filters label:has(input[type='datetime-local']) {
    grid-column: 1/-1;
  }
}
</style>
