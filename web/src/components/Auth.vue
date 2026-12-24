<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { ArrowRight, BadgeCheck, Compass, KeyRound, LockKeyhole, UserRound } from '@lucide/vue'
import { useSession } from '../stores/session'
import { continueAfterLogin } from '../router'
import { ApiError, post } from '../api'
import { useAction } from '../api/view'
import Modal from './Modal.vue'

defineOptions({ name: 'AuthDialog' })
const session = useSession()
const { busy, problem, perform } = useAction()
const username = ref('')
const firstInput = ref<HTMLInputElement>()
const password = ref('')
const newPassword = ref('')
const confirmPassword = ref('')
const register = ref(false)
const title = computed(() => {
  if (session.user) return session.user.must_change_password ? '首次登录 · 修改初始密码' : '修改密码'
  return register.value ? '注册新账号' : '登录 NEV Intelligence'
})

function switchMode() {
  problem.value = ''
  session.authNotice = ''
  register.value = !register.value
  password.value = ''
  firstInput.value?.focus()
}
function close() {
  if (!busy.value) session.closeAuth()
}

async function createAccount() {
  if (!/^[A-Za-z0-9_]{3,24}$/.test(username.value)) {
    firstInput.value?.focus()
    throw new Error('用户名需为 3 至 24 位，只能使用英文字母、数字或下划线。')
  }
  if (Array.from(password.value).length < 8) throw new Error('密码至少需要 8 位。')
  try {
    await post('/api/auth/register', { username: username.value, password: password.value })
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

function submit() {
  return perform(async () => {
    if (session.user) {
      if (newPassword.value !== confirmPassword.value) throw new Error('两次输入的新密码不一致')
      if (newPassword.value === password.value) throw new Error('新密码不能与当前密码相同')
      await session.changePassword(password.value, newPassword.value)
    } else {
      if (register.value) await createAccount()
      await session.login(username.value, password.value)
      await continueAfterLogin()
    }
  })
}
void nextTick(() => firstInput.value?.focus())
</script>

<template>
  <Modal compact class="access-dialog" :title="title" @close="close">
    <form class="stack" @submit.prevent="submit" @input="problem = ''">
      <p v-if="session.authNotice" role="status" class="notice">{{ session.authNotice }}</p>
      <template v-if="session.user">
        <p class="guide">
          正在修改 <b>{{ session.user.username }}</b> 的密码。<template
            v-if="session.user.must_change_password"
            >首次登录请用管理员提供的初始密码验证。</template
          >修改成功后，所有设备都需要重新登录。
        </p>
        <label
          >当前密码<span class="field"
            ><KeyRound :size="17" /><input
              id="currentPassword"
              ref="firstInput"
              v-model="password"
              type="password"
              required
              autocomplete="current-password" /></span
        ></label>
        <label
          >新密码<span class="field"
            ><LockKeyhole :size="17" /><input
              id="newPassword"
              v-model="newPassword"
              type="password"
              required
              minlength="8"
              placeholder="不少于 8 位"
              autocomplete="new-password" /></span
        ></label>
        <label
          >确认新密码<span class="field"
            ><BadgeCheck :size="17" /><input
              id="confirmPassword"
              v-model="confirmPassword"
              type="password"
              required
              minlength="8"
              autocomplete="new-password" /></span
        ></label>
      </template>
      <template v-else>
        <p v-if="register" class="guide">
          用户名使用 3 至 24 位英文字母、数字或下划线，密码至少 8 位。注册后可阅读已发布报告。
        </p>
        <p v-else class="guide">
          使用已有账号登录。新用户请先注册，使用预测工具需由管理员授予分析权限。
        </p>
        <label
          >用户名<span class="field"
            ><UserRound :size="17" /><input
              id="authUsername"
              ref="firstInput"
              v-model.trim="username"
              required
              :readonly="busy"
              autocomplete="username"
              autocapitalize="none"
              spellcheck="false"
              :placeholder="register ? '例如 sales_2026' : '请输入用户名'" /></span
        ></label>
        <label
          >密码<span class="field"
            ><LockKeyhole :size="17" /><input
              id="authPassword"
              v-model="password"
              required
              type="password"
              :readonly="busy"
              :minlength="register ? 8 : undefined"
              :autocomplete="register ? 'new-password' : 'current-password'"
              :placeholder="register ? '不少于 8 位' : '请输入密码'" /></span
        ></label>
      </template>
      <p v-if="problem" class="error" role="alert">{{ problem }}</p>
      <button
        :id="session.user ? 'changePasswordSubmit' : 'authSubmitBtn'"
        class="primary"
        :disabled="busy"
      >
        {{ busy ? '处理中…' : session.user ? '保存新密码' : register ? '注册并登录' : '立即登录' }}
        <ArrowRight :size="16" />
      </button>
      <footer v-if="!session.user">
        <button
          :id="register ? 'loginTab' : 'registerTab'"
          class="link"
          type="button"
          :disabled="busy"
          @click="switchMode"
        >
          {{ register ? '已有账号，返回登录' : '注册新账号' }}
        </button>
        <button id="continueGuest" type="button" :disabled="busy" @click="close">
          <Compass :size="15" /> 继续以游客身份浏览
        </button>
      </footer>
      <button v-else type="button" :disabled="busy" @click="close">取消</button>
    </form>
  </Modal>
</template>
<style scoped>
dialog.access-dialog {
  width: min(436px, 94vw);
  color: #102c38;
  border-radius: 18px;
}
.access-dialog :deep(.modal-inner) {
  padding: 0;
}
.access-dialog :deep(.modal-inner > header) {
  margin: 0;
  padding: 25px 24px 5px 28px;
  background: linear-gradient(166deg, #e4f9f4, white 70%);
}
.access-dialog :deep(.modal-inner h2) {
  font-size: 21px;
  letter-spacing: -0.03em;
}
.access-dialog form {
  padding: 0 28px 24px;
  gap: 17px;
}
.guide {
  font-size: 13px;
  line-height: 1.75;
  color: var(--muted);
}
.guide b {
  color: var(--ink);
}
.field {
  position: relative;
}
.field svg {
  position: absolute;
  left: 13px;
  top: 50%;
  transform: translateY(-50%);
  color: #74888f;
}
.field:focus-within svg {
  color: #0b756d;
}
.field input {
  padding-left: 39px;
  border-radius: 9px;
  min-height: 43px;
}
form button.primary {
  min-height: 43px;
  font-size: 14px;
  background: #0b756d;
  border-color: transparent;
}
form button.primary:hover {
  background: #095e58;
}
footer {
  display: flex;
  gap: 8px;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  padding-top: 14px;
  border-top: 1px solid var(--line);
}
footer button {
  font-size: 13px;
  min-height: 34px;
}
#continueGuest {
  padding: 5px 8px;
  border: 0;
  color: var(--muted);
}
#continueGuest:hover {
  color: #0b756d;
}
@media (max-width: 460px) {
  .access-dialog :deep(.modal-inner > header) {
    padding: 17px 15px 4px 20px;
  }
  .access-dialog :deep(.modal-inner h2) {
    font-size: 19px;
  }
  .access-dialog form {
    padding: 0 20px 18px;
    gap: 13px;
  }
}
</style>
