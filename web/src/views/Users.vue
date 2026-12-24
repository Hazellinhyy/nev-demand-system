<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import {
  Activity,
  ChevronDown,
  CircleHelp,
  KeyRound,
  ListFilter,
  LockKeyhole,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldCheck,
  UserCheck,
  UserMinus,
  UserPlus,
  UsersRound,
} from '@lucide/vue'
import { ApiError, patch, post } from '../api'
import { dateTime, fmt, useAction } from '../api/view'
import { useAdminPage, type Account, type AccountList } from '../api/users'
import { roleName, useSession, type User } from '../stores/session'
import Feedback from '../components/Feedback.vue'
import Modal from '../components/Modal.vue'
import AuditTrail from '../components/AuditTrail.vue'
import AdminPagination from '../components/AdminPagination.vue'

defineOptions({ name: 'UsersView' })

const session = useSession()
const auditActive = ref(false)
const auditOpened = ref(false)
const empty = { q: '', role: '', is_active: '' }
const filters = reactive({ ...empty })
const { data, loading, error, total, page, pageSize, refresh, go } = useAdminPage<AccountList>(
  '/api/admin/users',
  () => ({ ...filters, q: filters.q.trim() }),
)
const { busy, problem, perform } = useAction()
const summary = ref<AccountList['summary']>()
const roles = ref<Record<number, User['role']>>({})
const selected = ref<Account>()
const creating = ref(false)
const newName = ref('')
const newRole = ref<User['role']>('viewer')
const password = ref<HTMLInputElement>()
const adminImpact = '管理员可以管理账号和角色、审核和删除数据集、发布实验及执行数据更新。'
watch(data, (next, previous) => {
  if (!next) return
  summary.value = next.summary
  // 保留其他账号尚未提交的编辑，账号版本变化时采用服务端的新值。
  const versions = new Map(previous?.items.map((u) => [u.id, u.version]))
  roles.value = Object.fromEntries(
    next.items.map((u) => [u.id, versions.get(u.id) === u.version ? roles.value[u.id] : u.role]),
  )
  if (selected.value) selected.value = next.items.find((u) => u.id === selected.value?.id)
})
function openAudit() {
  auditActive.value = true
  auditOpened.value = true
}
function startCreate() {
  newName.value = ''
  newRole.value = 'viewer'
  problem.value = ''
  creating.value = true
}
function closeCreate() {
  if (busy.value) return
  problem.value = ''
  creating.value = false
}
function create() {
  if (!password.value) return
  return perform(async (signal) => {
    const user = await post<Account>('/api/admin/users', {
      username: newName.value,
      password: password.value?.value,
      role: newRole.value,
    })
    if (signal.aborted) return
    creating.value = false
    session.notify('已创建用户 ' + user.username + '，首次登录需要修改初始密码', 'success')
    await refresh()
  })
}
function update(user: Account, toggle = false) {
  const role = roles.value[user.id]
  const change = toggle
    ? user.is_active
      ? '正常启用 → 停用。该用户会立即退出，已有数据和报告保留。'
      : '已停用 → 正常启用。恢复后需重新登录。'
    : roleName[user.role] +
      ' → ' +
      roleName[role] +
      '。下次访问受限功能时生效。' +
      (role === 'admin' ? adminImpact : '')
  if (!confirm('用户「' + user.username + '」\n' + change + '\n确认继续？')) return
  return perform(async (signal) => {
    try {
      await patch('/api/admin/users/' + user.id, {
        version: user.version,
        ...(toggle ? { is_active: !user.is_active } : { role }),
      })
    } catch (e) {
      if (signal.aborted) return
      await refresh()
      if (e instanceof ApiError && e.status === 409) {
        throw new Error('该账号已被其他操作更新。请核对最新状态，再确认修改。', { cause: e })
      }
      throw e
    }
    if (signal.aborted) return
    session.notify('已更新用户 ' + user.username, 'success')
    await refresh()
  })
}
</script>

<template>
  <div class="stack">
    <div class="account-nav" role="group" aria-label="账号管理功能">
      <button id="usersTab" :aria-pressed="!auditActive" @click="auditActive = false">
        <UsersRound :size="17" /> 用户管理
      </button>
      <button id="auditTab" :aria-pressed="auditActive" :disabled="busy" @click="openAudit">
        <Activity :size="17" /> 操作审计
      </button>
    </div>
    <div v-show="!auditActive" class="stack">
      <section v-if="summary" id="userSummary" class="account-summary" aria-label="全库账号统计">
        <div>
          <span class="counter-icon"><UsersRound :size="20" /></span><small>全库注册账号</small
          ><b>{{ fmt(summary.total) }}</b>
        </div>
        <div>
          <span class="counter-icon enabled"><UserCheck :size="20" /></span><small>全库已启用</small
          ><b>{{ fmt(summary.active) }}</b>
        </div>
        <div>
          <span class="counter-icon paused"><UserMinus :size="20" /></span><small>全库已停用</small
          ><b>{{ fmt(summary.inactive) }}</b>
        </div>
        <div>
          <span class="counter-icon admins"><ShieldCheck :size="20" /></span><small>全库启用管理员</small
          ><b>{{ fmt(summary.active_admins) }}</b>
        </div>
      </section>
      <section class="panel stack account-list">
        <header class="section-head">
          <h2>
            用户列表 <small v-if="data" aria-live="polite">命中 {{ fmt(total) }} 个账号</small>
          </h2>
          <div class="toolbar">
            <button aria-label="刷新" title="刷新" :disabled="loading || busy" @click="refresh">
              <RefreshCw :size="15" />
            </button>
            <button id="createUserBtn" class="primary" :disabled="busy || !data" @click="startCreate">
              <UserPlus :size="16" />创建用户
            </button>
          </div>
        </header>
        <form class="account-filters" @submit.prevent="refresh">
          <label
            ><Search :size="16" />
            <input
              id="userFilter"
              aria-label="用户名"
              type="search"
              v-model="filters.q"
              :disabled="busy"
              placeholder="搜索用户名"
            />
          </label>
          <select id="roleFilter" aria-label="角色" v-model="filters.role" :disabled="busy">
            <option value="">全部角色</option>
            <option v-for="(name, role) in roleName" :key="role" :value="role">{{ name }}</option>
          </select>
          <select id="statusFilter" aria-label="状态" v-model="filters.is_active" :disabled="busy">
            <option value="">全部状态</option>
            <option value="true">已启用</option>
            <option value="false">已停用</option>
          </select>
          <button :disabled="busy"><ListFilter :size="15" />查询</button>
          <button type="button" class="link" @click="Object.assign(filters, empty)" :disabled="busy">
            <RotateCcw :size="14" />重置
          </button>
          <small>不含匿名游客</small>
        </form>
        <p v-if="problem && !creating" role="alert" class="error">{{ problem }}</p>
        <Feedback :error="error" :loading="loading" :empty="!data?.items.length" :on-retry="refresh" />
        <div class="table-wrap accounts" v-if="data?.items.length">
          <table>
            <thead>
              <tr>
                <th>用户名</th>
                <th>角色</th>
                <th>状态</th>
                <th>注册时间</th>
                <th>最近成功登录</th>
                <th>账号操作</th>
              </tr>
            </thead>
            <tbody id="userRows">
              <tr v-for="u in data.items" :key="u.id">
                <td class="user">
                  <div class="account">
                    <span :class="['avatar', u.role]" aria-hidden="true">{{
                      u.username[0]?.toUpperCase()
                    }}</span>
                    <div>
                      <strong>{{ u.username }}</strong>
                      <small>{{ u.id === session.user?.id ? '当前账号 · ' : '' }}ID {{ u.id }}</small>
                    </div>
                  </div>
                </td>
                <td class="role">
                  <div class="toolbar">
                    <select
                      :aria-label="u.username + ' 的角色'"
                      v-model="roles[u.id]"
                      :disabled="busy || loading || u.id === session.user?.id"
                    >
                      <option v-for="role in data.roles" :key="role" :value="role">
                        {{ roleName[role] }}
                      </option>
                    </select>
                    <button
                      v-if="roles[u.id] && roles[u.id] !== u.role"
                      class="primary"
                      @click="update(u)"
                      :disabled="busy || loading || u.id === session.user?.id"
                    >
                      保存角色
                    </button>
                  </div>
                </td>
                <td class="state">
                  <span :class="['state-label', { disabled: !u.is_active }]">{{ u.status_label }}</span>
                  <small v-if="u.must_change_password"><KeyRound :size="12" /> 待改密</small>
                </td>
                <td class="date" data-label="注册时间">
                  <time :datetime="u.created_at">{{ dateTime(u.created_at) }}</time>
                </td>
                <td class="date" data-label="最近成功登录">
                  <time v-if="u.last_login_at" :datetime="u.last_login_at">{{
                    dateTime(u.last_login_at)
                  }}</time><small v-else>暂无记录</small>
                </td>
                <td class="actions">
                  <div class="toolbar">
                    <button @click="selected = u" :disabled="loading || busy">详情</button>
                    <button
                      :class="{ danger: u.is_active }"
                      :disabled="busy || loading || u.id === session.user?.id"
                      @click="update(u, true)"
                    >
                      {{ u.is_active ? '停用' : '启用' }}
                    </button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <AdminPagination
          v-if="data"
          v-model:page-size="pageSize"
          :page="page"
          :total="total"
          :disabled="busy || loading"
          @go="go"
        />
      </section>
      <details class="panel permissions" v-if="data">
        <summary><CircleHelp :size="16" />角色权限与账号管理说明<ChevronDown :size="16" /></summary>
        <p v-for="role in data.roles" :key="role">{{ data.role_descriptions[role] }}</p>
        <p>停用账号后保留已有资料和操作记录。不能停用或降级当前账号。列表时间均为北京时间。</p>
      </details>
    </div>
    <AuditTrail v-if="auditOpened" v-show="auditActive" :active="auditActive" />
    <Modal compact class="create-account" title="创建用户" v-if="creating && data" @close="closeCreate">
      <form class="stack" @submit.prevent="create" autocomplete="off">
        <label
          >用户名<input
            id="createUsername"
            v-model.trim="newName"
            :disabled="busy"
            required
            pattern="[A-Za-z0-9_]{3,24}"
            title="3 至 24 位字母、数字或下划线"
            autocomplete="off"
            placeholder="3 至 24 位字母、数字或下划线"
        /></label>
        <label
          >初始密码<input
            id="createPassword"
            type="password"
            ref="password"
            :disabled="busy"
            required
            minlength="8"
            placeholder="不少于 8 位"
            autocomplete="new-password"
        /></label>
        <label
          >角色<select id="createRole" v-model="newRole" :disabled="busy">
            <option v-for="role in data.roles" :key="role" :value="role">{{ roleName[role] }}</option>
          </select></label
        >
        <p class="access-info">
          <LockKeyhole :size="16" /><span
            >{{
              newRole === 'admin' ? adminImpact : data.role_descriptions[newRole] + '。'
            }}新账号首次登录须修改初始密码。</span
          >
        </p>
        <p v-if="problem" class="error" role="alert">{{ problem }}</p>
        <div class="create-actions">
          <button type="button" :disabled="busy" @click="closeCreate">取消</button>
          <button id="submitUser" class="primary" :disabled="busy">
            <UserPlus :size="16" />确认创建
          </button>
        </div>
      </form>
    </Modal>
    <Modal
      v-if="selected"
      class="account-detail"
      :title="'账号详情 · ' + selected.username"
      @close="selected = undefined"
    >
      <div class="stack">
        <div class="account profile">
          <span :class="['avatar', selected.role]" aria-hidden="true">{{
            selected.username[0]?.toUpperCase()
          }}</span>
          <div>
            <strong>{{ roleName[selected.role] }}</strong>
            <small>ID {{ selected.id }}</small>
          </div>
          <span :class="['state-label', 'push', { disabled: !selected.is_active }]">{{
            selected.status_label
          }}</span>
        </div>
        <dl class="facts">
          <div>
            <dt>注册时间</dt>
            <dd>{{ dateTime(selected.created_at) }}</dd>
          </div>
          <div>
            <dt>最近成功登录</dt>
            <dd>{{ selected.last_login_at ? dateTime(selected.last_login_at) : '暂无记录' }}</dd>
          </div>
        </dl>
        <p class="access-info">
          <ShieldCheck :size="17" /><span
            >{{ selected.role_description }}。{{
              selected.must_change_password ? '待修改初始密码。' : ''
            }}</span
          >
        </p>
        <AuditTrail :target-id="selected.id" />
      </div>
    </Modal>
  </div>
</template>

<style scoped>
.account-nav {
  display: flex;
  gap: 26px;
  border-bottom: 1px solid var(--line);
}
.account-nav button {
  border: none;
  background: transparent;
  color: var(--muted);
  font-size: 14px;
  padding: 3px 2px 13px;
  border-radius: 0;
  margin-bottom: -1px;
  border-bottom: 2px solid transparent;
}
.account-nav button[aria-pressed='true'] {
  color: #0b756d;
  border-color: currentColor;
}
.account-summary {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  align-items: center;
  background: white;
  padding: 19px 0;
  border: 1px solid var(--line);
  border-radius: 14px;
}
.account-summary > div {
  display: grid;
  grid-template-columns: auto 1fr;
  padding-inline: clamp(14px, 2vw, 32px);
  column-gap: 14px;
  align-items: center;
  border-left: 1px solid var(--line);
}
.account-summary > div:first-child {
  border-left: none;
}
.account-summary b {
  font-size: 24px;
  line-height: 1.3;
  letter-spacing: -0.03em;
}
.counter-icon,
.avatar {
  display: grid;
  place-items: center;
  width: 42px;
  height: 42px;
  background: #edf3f7;
  border-radius: 12px;
  color: #355870;
  grid-row: span 2;
}
.counter-icon.enabled,
.avatar.admin {
  background: #e1f6ee;
  color: #0b756d;
}
.counter-icon.paused {
  background: #fff2e0;
  color: #aa631e;
}
.counter-icon.admins {
  background: #102c38;
  color: #61e6c3;
}
.account-list h2 small {
  vertical-align: middle;
  font-weight: 500;
  margin-left: 7px;
  letter-spacing: 0;
}
.account-filters {
  display: flex;
  gap: 10px;
  align-items: center;
}
.account-filters label {
  position: relative;
  flex: 1;
  max-width: 290px;
}
.account-filters label svg {
  position: absolute;
  top: 50%;
  left: 12px;
  transform: translateY(-50%);
  color: var(--muted);
}
#userFilter {
  padding-left: 36px;
  width: 100%;
}
.account-filters select {
  min-width: 116px;
}
.account-filters small {
  margin-left: auto;
}
.accounts {
  margin-top: 0;
  border: 0;
  border-radius: 8px 8px 0 0;
  border-bottom: 1px solid var(--line);
}
.account {
  display: flex;
  gap: 10px;
  align-items: center;
}
.account strong {
  display: block;
  overflow-wrap: anywhere;
  font-weight: 600;
  line-height: 1.45;
}
.account small {
  display: block;
  font-size: 11px;
  margin-top: 3px;
}
.avatar {
  width: 34px;
  height: 34px;
  color: #506077;
  font-weight: 650;
  font-size: 14px;
  border-radius: 50%;
  flex-shrink: 0;
}
.avatar.analyst {
  background: #e7edfc;
  color: #475bbc;
}
.state-label {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  color: #0b756d;
  font-size: 12px;
  font-weight: 550;
}
.state-label::before {
  content: '';
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}
.state-label.disabled {
  color: var(--danger);
}
.state small {
  display: block;
  color: #92510d;
}
.role select {
  border-color: transparent;
  color: var(--ink);
  background-color: #f3f6f7;
}
.role select:enabled:hover {
  border-color: #b9cecb;
}
.role button {
  padding-inline: 8px;
}
.date time {
  display: block;
  width: 11ch;
  font-size: 12px;
  white-space: normal;
  color: var(--muted);
  line-height: 1.55;
}
.date time::first-line {
  color: var(--ink);
}
.actions button {
  border-color: transparent;
  padding-inline: 5px;
  color: #0b756d;
  background: transparent;
}
.actions button.danger {
  color: var(--danger);
}
.permissions {
  font-size: 13px;
  color: var(--muted);
  padding-block: 15px;
}
.permissions summary {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--ink);
}
.permissions summary svg:last-child {
  margin-left: auto;
}
.permissions[open] summary svg:last-child {
  transform: rotate(180deg);
}
.permissions p + p {
  margin-top: 6px;
}
.access-info {
  display: flex;
  gap: 9px;
  font-size: 13px;
  color: #235c58;
  background: #eef8f6;
  padding: 12px 14px;
  border-radius: 9px;
}
.access-info svg {
  margin-top: 2px;
}
.create-actions {
  display: flex;
  justify-content: end;
  gap: 8px;
}
dialog.create-account {
  width: min(420px, 94vw);
}
dialog.account-detail {
  margin: 0 0 0 auto;
  height: 100dvh;
  max-height: 100dvh;
  width: min(545px, 98vw);
  border-radius: 14px 0 0 14px;
}
.profile {
  border-top: 1px solid var(--line);
  padding-top: 18px;
}
.profile .avatar {
  width: 44px;
  height: 44px;
  font-size: 18px;
}
@media (max-width: 1100px) {
  .account-summary > div {
    column-gap: 10px;
    padding-inline: 14px;
  }
  .counter-icon {
    width: 36px;
    height: 36px;
  }
  .account-filters select {
    min-width: 0;
  }
  .account-filters small {
    display: none;
  }
}
@media (max-width: 740px) {
  .account-summary {
    grid-template-columns: repeat(2, 1fr);
    row-gap: 16px;
    padding-block: 14px;
  }
  .account-summary > div {
    padding-inline: 11px;
    column-gap: 8px;
  }
  .account-summary > div:nth-child(3) {
    border-left: none;
  }
  .account-summary b {
    font-size: 21px;
  }
  .account-list h2 small {
    display: block;
    margin: 2px 0 0;
  }
  .account-filters {
    display: grid;
    grid-template-columns: 1fr 1fr auto auto;
    gap: 6px;
  }
  .account-filters label {
    grid-column: 1/-1;
    max-width: none;
  }
  .account-filters button,
  .account-filters select {
    padding-inline: 6px;
  }
  .account-filters button svg {
    display: none;
  }
  .accounts {
    max-height: none;
  }
  .accounts table,
  .accounts tbody {
    display: block;
    white-space: normal;
  }
  .accounts thead {
    position: absolute;
    clip-path: inset(50%);
  }
  .accounts tr {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    row-gap: 11px;
    align-items: center;
    padding: 15px 0;
    border-top: 1px solid var(--line);
  }
  .accounts td {
    border: none;
    padding: 0;
  }
  .user {
    order: -1;
  }
  .state {
    order: -1;
    text-align: right;
  }
  .role {
    order: 1;
  }
  .actions {
    order: 2;
  }
  .actions .toolbar {
    justify-content: end;
  }
  .accounts td.date {
    font-size: 11px;
    color: var(--muted);
  }
  .date::before {
    content: attr(data-label);
    display: block;
  }
  .date time {
    width: auto;
  }
  .role select,
  .actions button,
  .role button {
    min-height: 34px;
  }
}
</style>
