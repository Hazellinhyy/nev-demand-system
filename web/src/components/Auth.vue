<script setup lang="ts">
import { ref, nextTick } from 'vue'
import { useSession } from '../stores/session'
import { useAction } from '../api/view'
import Modal from './Modal.vue'

defineOptions({ name: 'AuthDialog' })
const session = useSession()
const { busy, problem, perform } = useAction()
const username = ref('')
const loginInput = ref<HTMLInputElement>()
const password = ref('')
const register = ref(false)
function switchMode() {
  problem.value = ''
  register.value = !register.value
  password.value = ''
  loginInput.value?.focus()
}
void nextTick(() => loginInput.value?.focus())
</script>

<template>
  <Modal
    compact
    :title="register ? '注册新账号' : '登录 NEV Intelligence'"
    @close="!busy && (session.authOpen = false)"
  >
    <form class="stack" @submit.prevent="perform(() => session.login(username, password, register))">
      <p v-if="register" class="notice">首次注册的账号为管理员，后续新账号默认为只读用户。</p>
      <label
        >用户名<input
          id="authUsername"
          ref="loginInput"
          v-model.trim="username"
          required
          autocomplete="username"
          placeholder="3 至 24 位字母、数字或下划线"
      /></label>
      <label
        >密码<input
          id="authPassword"
          v-model="password"
          required
          type="password"
          :autocomplete="register ? 'new-password' : 'current-password'"
          placeholder="不少于 8 位"
      /></label>
      <p v-if="problem" class="error" role="alert">{{ problem }}</p>
      <button id="authSubmitBtn" class="primary" :disabled="busy">
        {{ busy ? '处理中…' : register ? '注册并登录' : '立即登录' }}
      </button>
      <button
        :id="register ? 'loginTab' : 'registerTab'"
        class="link"
        type="button"
        :disabled="busy"
        @click="switchMode"
      >
        {{ register ? '已有账号，返回登录' : '注册新账号' }}
      </button>
    </form>
  </Modal>
</template>
