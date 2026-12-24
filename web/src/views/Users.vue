<script setup lang="ts">
import { ref, watch } from 'vue'
import { RefreshCw } from '@lucide/vue'
import { patch } from '../api'
import { dateTime, useAction, useLoad } from '../api/view'
import { roleName, useSession, type User } from '../stores/session'
import Feedback from '../components/Feedback.vue'

defineOptions({ name: 'UsersView' })

interface Account extends User {
  is_active: boolean
  created_at: string
}
interface AuditLog {
  id: number
  actor_username: string
  action: string
  target_type: string
  target_id: string
  result: string
  detail: string | null
  created_at: string
}
const session = useSession()
const { data, loading, error, load } = useLoad<{
  items: Account[]
  roles: User['role'][]
  role_descriptions: Record<string, string>
}>()
const {
  data: logs,
  loading: waiting,
  error: auditError,
  load: audit,
} = useLoad<{ total: number; items: AuditLog[] }>()
const { busy, problem, perform } = useAction()
const roles = ref<Record<number, User['role']>>({})
const refreshLogs = () => audit('/api/admin/audit-logs?limit=100')
watch(data, (users) => {
  roles.value = Object.fromEntries(users?.items.map((u) => [u.id, u.role]) || [])
})
function refresh() {
  return Promise.all([load('/api/admin/users'), refreshLogs()])
}
function update(u: Account, toggle = false) {
  const action = toggle ? (u.is_active ? '停用' : '启用') : '调整为' + roleName[roles.value[u.id]]
  if (!confirm('用户「' + u.username + '」将' + action + '，确认继续？')) return
  return perform(async (signal) => {
    await patch(
      '/api/admin/users/' + u.id,
      toggle ? { is_active: !u.is_active } : { role: roles.value[u.id] },
    )
    if (signal.aborted) return
    session.notify('已更新用户 ' + u.username, 'success')
    await refresh()
  })
}
void refresh()
</script>

<template>
  <div class="stack">
    <Feedback :error="error" :loading="loading" :on-retry="refresh" />
    <p class="error" v-if="problem">{{ problem }}</p>
    <template v-if="data">
      <div class="kpis">
        <div class="kpi" v-for="role in data.roles" :key="role">
          <small>{{ role }}</small>
          <h2>{{ roleName[role] }}</h2>
          <span>{{ data.role_descriptions[role] }}</span>
        </div>
      </div>
      <section class="panel">
        <header class="section-head">
          <h2>用户列表 · {{ data.items.length }} 人</h2>
          <button :disabled="busy" @click="refresh"><RefreshCw :size="15" />刷新</button>
        </header>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>用户名</th>
                <th>注册时间</th>
                <th>状态</th>
                <th>角色</th>
                <th>账号操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="u in data.items" :key="u.id">
                <td>
                  {{ u.username }} <span class="tag" v-if="u.id === session.user?.id">当前账号</span>
                </td>
                <td>{{ dateTime(u.created_at) }}</td>
                <td>
                  <span :class="['tag', u.is_active ? 'good' : 'bad']">{{
                    u.is_active ? '正常启用' : '已禁用'
                  }}</span>
                </td>
                <td>
                  <div class="toolbar">
                    <select
                      :aria-label="u.username + ' 的角色'"
                      v-model="roles[u.id]"
                      :disabled="busy || u.id === session.user?.id"
                    >
                      <option v-for="role in data.roles" :key="role" :value="role">
                        {{ roleName[role] }}
                      </option>
                    </select>
                    <button
                      @click="update(u)"
                      :disabled="busy || !roles[u.id] || roles[u.id] === u.role"
                    >
                      保存角色
                    </button>
                  </div>
                </td>
                <td>
                  <button
                    :class="{ danger: u.is_active }"
                    :disabled="busy || u.id === session.user?.id"
                    @click="update(u, true)"
                  >
                    {{ u.is_active ? '停用' : '启用' }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>
    <section class="panel">
      <header class="section-head">
        <h2>操作审计</h2>
        <small>最近 {{ logs?.total || 0 }} 条</small>
      </header>
      <Feedback
        :loading="waiting"
        :error="auditError"
        :empty="!logs?.items.length"
        :on-retry="refreshLogs"
      />
      <div class="table-wrap" v-if="logs?.items.length">
        <table>
          <thead>
            <tr>
              <th>时间</th>
              <th>账号</th>
              <th>事件</th>
              <th>对象</th>
              <th>结果</th>
              <th>详情</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="r in logs.items" :key="r.id">
              <td>{{ dateTime(r.created_at) }}</td>
              <td>{{ r.actor_username }}</td>
              <td>{{ r.action }}</td>
              <td>{{ r.target_type }} · {{ r.target_id }}</td>
              <td>{{ r.result }}</td>
              <td class="wrap">{{ r.detail || '—' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>
