<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref } from 'vue'
import {
  ArrowRight,
  BadgeCheck,
  BookOpen,
  ChartNoAxesCombined,
  CircleAlert,
  Clock3,
  Eye,
  EyeOff,
  KeyRound,
  LockKeyhole,
  ShieldCheck,
  UserRound,
} from '@lucide/vue'
import { roleName, useSession } from '../stores/session'
import { continueAfterLogin, sections } from '../router'
import { ApiError, post } from '../api'
import { useAction } from '../api/view'
import Modal from './Modal.vue'

defineOptions({ name: 'AuthDialog' })
const session = useSession()
const { busy, problem, perform } = useAction()
const form = ref<HTMLFormElement>()
const username = ref('')
const register = ref(false)
const passwords = reactive({
  authPassword: '',
  currentPassword: '',
  newPassword: '',
  confirmPassword: '',
})
type PasswordKey = keyof typeof passwords
const visible = ref<PasswordKey>()
const changeFields = [
  { id: 'currentPassword', label: '当前密码', icon: KeyRound, placeholder: '请输入当前密码' },
  { id: 'newPassword', label: '新密码', icon: LockKeyhole, placeholder: '不少于 8 位' },
  { id: 'confirmPassword', label: '确认新密码', icon: BadgeCheck, placeholder: '再次输入新密码' },
] as const
const fields = computed(() =>
  session.user
    ? changeFields
    : [
        {
          id: 'authPassword' as const,
          label: '密码',
          icon: LockKeyhole,
          placeholder: register.value ? '不少于 8 位' : '请输入密码',
        },
      ],
)
const title = computed(() => {
  if (session.user) return session.user.must_change_password ? '修改初始密码' : '修改密码'
  return register.value ? '注册新账号' : '登录新能源车市'
})
const destination = computed(() => sections.find((entry) => entry.path === session.destination?.path))
const showDemo = computed(() => session.showcase === true && !session.user && !register.value)
const demoNotice = '公开演示账号只能在演示入口使用。请双击项目启动脚本，或使用本机已有账号。'
const localService = ['127.0.0.1:8000', '127.0.0.1:8002'].includes(window.location.host)

// 仅用于临时答辩库中 README 已公开的账号。与手动登录共用服务端认证和权限校验。
const demos = [
  { role: 'analyst', id: 'demoAnalyst', icon: ChartNoAxesCombined, task: '预测与比较' },
  { role: 'admin', id: 'demoAdmin', icon: ShieldCheck, task: '管理与发布' },
  { role: 'viewer', id: 'demoViewer', icon: BookOpen, task: '阅读报告' },
] as const
type Demo = (typeof demos)[number]
const preferred = computed(() => (destination.value?.access === 'admin' ? 'admin' : 'analyst'))
const entering = ref<Demo['role']>()

function focusFirst() {
  const id = showDemo.value
    ? demos.find((d) => d.role === preferred.value)?.id
    : session.user
      ? 'currentPassword'
      : 'authUsername'
  form.value?.querySelector<HTMLElement>('#' + id)?.focus()
}
onMounted(focusFirst)

function switchMode() {
  problem.value = ''
  session.authNotice = ''
  register.value = !register.value
  passwords.authPassword = ''
  visible.value = undefined
  void nextTick(focusFirst)
}
function close() {
  if (!busy.value) session.closeAuth()
}

async function createAccount() {
  if (!/^[A-Za-z0-9_]{3,24}$/.test(username.value)) {
    focusFirst()
    throw new Error('用户名需为 3 至 24 位，只能使用英文字母、数字或下划线。')
  }
  if (Array.from(passwords.authPassword).length < 8) throw new Error('密码至少需要 8 位。')
  try {
    await post('/api/auth/register', { username: username.value, password: passwords.authPassword })
  } catch (error) {
    if (error instanceof ApiError && error.status === 409)
      throw new Error('用户名已被使用，请换一个用户名。如果是你的账号，请返回登录。', {
        cause: error,
      })
    throw error
  }
  // 账号已创建。自动登录若中断，下一次提交只重试登录。
  register.value = false
  session.authNotice = '注册成功。请使用刚注册的账号登录。'
}

function submit(demo?: Demo) {
  if (demo && !showDemo.value) return
  return perform(async () => {
    visible.value = undefined
    if (session.user) {
      const { currentPassword, newPassword, confirmPassword } = passwords
      if (newPassword !== confirmPassword) throw new Error('两次输入的新密码不一致')
      if (newPassword === currentPassword) throw new Error('新密码不能与当前密码相同')
      await session.changePassword(currentPassword, newPassword)
      return
    }
    if (register.value) await createAccount()
    entering.value = demo?.role
    try {
      if (demo) await session.loginDemo(demo.role)
      else await session.login(username.value, passwords.authPassword)
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        if (demo)
          throw new Error('该演示账号无法登录。若密码已修改，请在下方用新密码登录。', { cause: error })
        if (!session.showcase && /^demo_/i.test(username.value))
          throw new Error(demoNotice, { cause: error })
      }
      throw error
    } finally {
      entering.value = undefined
    }
    await continueAfterLogin()
  })
}
</script>

<template>
  <Modal compact class="access-dialog" :title="title" @close="close">
    <img src="/nev.svg" alt="" class="mark" width="36" height="36" />
    <form ref="form" :class="{ showcase: showDemo }" @submit.prevent="submit()" @input="problem = ''">
      <p v-if="session.user" class="guide">
        <b>{{ session.user.username }}</b>，<template v-if="session.user.must_change_password"
          >首次登录请用初始密码验证身份。</template
        >修改密码后，所有设备都需要重新登录。
      </p>
      <p v-else-if="register" class="guide">
        用户名使用 3 至 24 位英文字母、数字或下划线。注册后可阅读已发布报告，预测权限由管理员授予。
      </p>
      <p v-else-if="destination" class="guide">
        登录后继续访问<b>「{{ destination.title }}」</b>。<template v-if="destination.access === 'admin'"
          >仅限管理员。</template
        ><template v-else-if="destination.access === 'analyst'">需要分析员或管理员权限。</template>
      </p>
      <p v-else-if="!showDemo" class="guide">登录后可查看已发布的报告。分析员还可预测销量、比较模型。</p>
      <p v-if="session.authNotice" role="status" class="notice">{{ session.authNotice }}</p>
      <section v-if="showDemo" class="demo" aria-label="答辩演示">
        <h3>选择演示身份，直接进入</h3>
        <div class="roles">
          <button
            v-for="item in demos"
            :id="item.id"
            :key="item.role"
            type="button"
            :data-demo-role="item.role"
            :aria-label="roleName[item.role]"
            :aria-describedby="item.id + 'Task'"
            :class="{ preferred: item.role === preferred }"
            :disabled="busy"
            @click="submit(item)"
          >
            <component :is="item.icon" :size="22" aria-hidden="true" />
            <b>{{ roleName[item.role] }}</b>
            <span :id="item.id + 'Task'">{{ entering === item.role ? '正在登录…' : item.task }}</span>
          </button>
        </div>
        <p><Clock3 :size="14" aria-hidden="true" />临时演示服务停止时会清除本次数据，请提前导出报告。</p>
        <div class="divider">或使用账号登录</div>
      </section>
      <div v-if="!session.user" class="control">
        <label for="authUsername">用户名</label>
        <div class="field">
          <UserRound :size="17" aria-hidden="true" />
          <input
            id="authUsername"
            v-model.trim="username"
            required
            :readonly="busy"
            autocomplete="username"
            autocapitalize="none"
            spellcheck="false"
            :placeholder="register ? '例如 sales_2026' : '请输入用户名'"
          />
        </div>
      </div>
      <div v-for="field in fields" :key="field.id" class="control">
        <label :for="field.id">{{ field.label }}</label>
        <div class="field">
          <component :is="field.icon" :size="17" aria-hidden="true" />
          <input
            :id="field.id"
            v-model="passwords[field.id]"
            required
            :readonly="busy"
            :type="visible === field.id ? 'text' : 'password'"
            :minlength="
              register || field.id === 'newPassword' || field.id === 'confirmPassword' ? 8 : undefined
            "
            :autocomplete="
              register || field.id === 'newPassword' || field.id === 'confirmPassword'
                ? 'new-password'
                : 'current-password'
            "
            :placeholder="field.placeholder"
          />
          <button
            type="button"
            class="reveal"
            :aria-label="(visible === field.id ? '隐藏' : '显示') + field.label"
            :aria-controls="field.id"
            :disabled="busy"
            @click="visible = visible === field.id ? undefined : field.id"
          >
            <EyeOff v-if="visible === field.id" :size="17" aria-hidden="true" />
            <Eye v-else :size="17" aria-hidden="true" />
          </button>
        </div>
      </div>
      <p v-if="problem" class="error" role="alert">
        <CircleAlert :size="16" aria-hidden="true" />
        <span>
          {{ problem }}
          <a
            v-if="problem === demoNotice && !showDemo && localService"
            href="http://127.0.0.1:8003/"
            rel="noreferrer"
            >打开演示首页</a
          >
        </span>
      </p>
      <button
        :id="session.user ? 'changePasswordSubmit' : 'authSubmitBtn'"
        class="primary"
        :disabled="busy"
      >
        {{
          busy && !entering
            ? '处理中…'
            : session.user
              ? '保存新密码'
              : register
                ? '注册并登录'
                : '立即登录'
        }}
        <ArrowRight :size="16" aria-hidden="true" />
      </button>
      <footer v-if="!session.user">
        <button
          :id="register ? 'loginTab' : 'registerTab'"
          type="button"
          :disabled="busy"
          @click="switchMode"
        >
          {{ register ? '已有账号，返回登录' : '注册新账号' }}
        </button>
        <button id="continueGuest" type="button" :disabled="busy" @click="close">返回浏览</button>
      </footer>
      <button v-else type="button" class="cancel" :disabled="busy" @click="close">取消</button>
    </form>
  </Modal>
</template>

<style scoped>
dialog.access-dialog {
  --blue: #2959dc;
  --ink: #122449;
  --muted: #566785;
  --line: #d9e0ed;
  --gutter: clamp(20px, 6vw, 30px);
  width: min(444px, 94vw);
  max-height: 94dvh;
  color: var(--ink);
  background: white;
  box-shadow: 0 24px 80px #0e204f40;
  border-radius: 20px;
}
dialog.access-dialog::backdrop {
  background: #0f203a75;
  backdrop-filter: blur(4px);
}
.access-dialog :deep(.modal-inner) {
  padding: var(--gutter) var(--gutter) 20px;
}
.access-dialog :deep(.modal-inner > header) {
  margin: 0 0 16px 48px;
  min-height: 36px;
  flex-wrap: nowrap;
}
.access-dialog :deep(.modal-inner h2) {
  font-size: 21px;
  font-weight: 680;
  letter-spacing: -0.02em;
}
.mark {
  position: absolute;
  top: var(--gutter);
  left: var(--gutter);
  width: 36px;
  color: var(--blue);
}
form {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 15px;
}
.guide,
.demo h3 {
  color: var(--muted);
  font-size: 13px;
  font-weight: 400;
  line-height: 1.65;
}
.guide b,
label {
  color: var(--ink);
}
.roles {
  display: grid;
  gap: 9px;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  margin: 10px 0;
}
.roles button {
  padding: 14px 2px 11px;
  flex-direction: column;
  gap: 2px;
  border: 1px solid var(--line);
  border-radius: 12px;
}
.roles svg {
  margin-bottom: 5px;
}
.roles b {
  font-size: 14px;
}
.roles span,
.demo p,
.divider {
  color: var(--muted);
  font-size: 12px;
  font-weight: 400;
}
.roles .preferred,
form button.primary {
  background: var(--blue);
  border-color: var(--blue);
  color: white;
}
.roles .preferred span {
  color: white;
}
.showcase button.primary {
  color: var(--blue);
  background: white;
  border-color: #a7bcf9;
}
.roles button:not(:disabled):hover,
form .cancel:hover,
form .reveal:hover,
.access-dialog :deep(button.icon:hover) {
  background: #f1f5ff;
  border-color: #b4c6fc;
  color: var(--blue);
}
.roles button.preferred:not(:disabled):hover,
form button.primary:not(:disabled):hover {
  background: #1e47bc;
  color: white;
  border-color: #1e47bc;
}
.demo p,
.error {
  display: flex;
  align-items: flex-start;
  gap: 6px;
}
.demo p svg,
.error svg {
  margin-top: 3px;
}
.divider {
  display: flex;
  gap: 12px;
  align-items: center;
  margin-top: 16px;
}
.divider::before,
.divider::after {
  content: '';
  height: 1px;
  background: #e4eaf4;
  flex: 1;
}
.control {
  display: grid;
  gap: 6px;
}
.field {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 0 4px 0 13px;
  border: 1px solid #cbd5e5;
  border-radius: 9px;
  color: var(--muted);
}
.field:focus-within {
  border-color: var(--blue);
  box-shadow: 0 0 0 3px #2959dc17;
  color: var(--blue);
}
.field input {
  background: transparent;
  border: none;
  border-radius: 0;
  color: var(--ink);
  padding: 8px 0;
  outline: none;
  min-height: 42px;
  font-size: 14px;
}
.reveal {
  min-width: 34px;
  min-height: 34px;
  padding: 0;
  border: 0;
  color: var(--muted);
}
.access-dialog :deep(button:focus-visible) {
  outline-color: var(--blue);
}
form button.primary {
  font-size: 14px;
  min-height: 44px;
  gap: 8px;
  border-radius: 9px;
  margin-top: 2px;
}
.notice,
.error {
  padding: 9px 12px;
}
.notice {
  color: #214793;
  background: #f1f5ff;
  border-color: #d9e4ff;
}
footer {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 2px 8px;
  flex-wrap: wrap;
}
footer button,
#continueGuest {
  color: var(--blue);
  padding: 3px 0;
  min-height: 31px;
  background: none;
  border: none;
}
#continueGuest {
  color: var(--muted);
}
footer button:not(:disabled):hover {
  color: var(--blue);
  background: none;
  text-decoration: underline;
}
.cancel {
  border-color: var(--line);
  color: var(--muted);
}
@media (max-width: 460px) {
  .access-dialog :deep(.modal-inner h2) {
    font-size: 19px;
  }
  .field input {
    font-size: 16px;
  }
  form {
    gap: 13px;
  }
  .roles {
    gap: 6px;
  }
}
</style>
