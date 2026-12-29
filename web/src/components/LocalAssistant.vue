<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  ArrowUp,
  ArrowUpRight,
  ChartNoAxesCombined,
  CircleHelp,
  Cpu,
  ListOrdered,
  ChartBar,
  PlugZap,
  Scale,
  Sparkles,
  Table2,
} from '@lucide/vue'
import { api, ApiError } from '../api'
import { sourceLink } from '../api/freshness'
import { versionTitle } from '../api/terms'
import { useLoad } from '../api/view'
import { useSession } from '../stores/session'
import Modal from './Modal.vue'

interface Answer {
  title: string
  answer: string
  model: string | null
  notice: string
  source: string
  columns: string[]
  rows: string[][]
  url: string | null
  version_digest: string
  follow_up: string | null
}

const emit = defineEmits<{ close: [] }>()
const session = useSession()
const { data, loading, error, load, reset } = useLoad<Answer>()
const input = ref<HTMLTextAreaElement>()
const body = ref<HTMLElement>()
const draft = ref('')
const submitted = ref('')
const digest = computed(() =>
  session.version === 'extended' ? session.versions?.extended_digest : session.versions?.baseline_digest,
)
const examples = computed(() => {
  const items = [
    { icon: ChartNoAxesCombined, text: 'Model Y 最近三个月销量走势如何？' },
    { icon: ListOrdered, text: '最新月新能源车销量前三名是谁？' },
    { icon: PlugZap, text: '全国充电设施同比增长多少？' },
    { icon: CircleHelp, text: '销量能代表真实需求吗？' },
    { icon: ChartBar, text: '哪种动力对样本销量同比增长贡献最大？' },
  ]
  if (session.analyst) items.push({ icon: Scale, text: 'Model Y 预测三个月哪种方法误差更小？' })
  return items
})
const article = computed(() => {
  const url = data.value?.url
  return url?.startsWith('https://www.nea.gov.cn/') ? sourceLink(url) : undefined
})
const detail = computed(() => {
  const url = data.value?.url
  return url?.startsWith('#/') ? url : undefined
})

// 问答可从没有版本选择器的页面打开。先取得当前版本，再允许提交。
watch(
  digest,
  (value) => {
    if (!value) void session.updateConfig()
  },
  { immediate: true },
)
watch(
  [
    () => session.user,
    () => session.analyst,
    () => session.version,
    () => session.revision,
    () => session.energy,
    digest,
  ],
  () => {
    reset()
    submitted.value = ''
    draft.value = ''
  },
  { flush: 'sync' },
)

function ask(text: string) {
  const question = text.trim()
  const version = digest.value
  if (!question || question.length > 180 || !version || (loading.value && question === submitted.value))
    return
  submitted.value = question
  draft.value = ''
  if (body.value) body.value.scrollTop = 0
  const url = session.analyst ? '/api/forecast/ask' : '/api/market/ask'
  void load(async (signal) => {
    const result = await api<Answer>(url, {
      method: 'POST',
      body: JSON.stringify({ question, version_digest: version, energy_type: session.energy }),
      signal,
    }).catch((e) => {
      if (!signal.aborted && e instanceof ApiError && e.status === 409) void session.updateConfig()
      throw e
    })
    if (result.version_digest !== version) throw new Error('回答与当前数据版本不符，请重新提问。')
    return result
  })
}

function onEnter(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229 || event.shiftKey) return
  event.preventDefault()
  ask(draft.value)
}

function fill(text: string) {
  draft.value = text.slice(0, 180)
  input.value?.focus()
}
</script>

<template>
  <Modal id="localAssistant" title="车市 AI 助手" @close="emit('close')">
    <div class="scope">
      <b><Cpu :size="15" aria-hidden="true" />端侧问答</b>
      <span>{{ session.energy }}</span>
      <span>{{ versionTitle(session.version) }} · 销量截至 {{ session.cutoff || '—' }}</span>
    </div>
    <div ref="body" class="conversation">
      <p v-if="!digest && session.configError" role="alert" class="error">
        {{ session.configError }}
        <button type="button" @click="session.updateConfig()">重新读取</button>
      </p>
      <p v-else-if="!digest" role="status" class="placeholder">正在读取数据版本…</p>
      <p v-if="loading || error || data" class="question">{{ submitted }}</p>
      <div v-if="loading" class="placeholder" role="status">
        <i class="spinner" aria-hidden="true"></i>正在核对数据并整理回答…
        <button type="button" class="link" @click="reset">取消</button>
      </div>
      <div v-else-if="error" class="error toolbar" role="alert">
        <p>{{ error }}</p>
        <button type="button" @click="ask(submitted)">重试</button>
      </div>
      <article v-else-if="data" id="askResult" aria-live="polite">
        <p class="origin" v-if="data.model">
          <Sparkles :size="15" aria-hidden="true" />本机模型 {{ data.model }} · 依据原始数据生成解读
        </p>
        <p v-else class="origin"><Table2 :size="15" aria-hidden="true" />系统数据直查</p>
        <h3>{{ data.title }}</h3>
        <p class="answer">{{ data.answer }}</p>
        <p v-if="data.notice" class="note">{{ data.notice }}</p>
        <div class="evidence" v-if="data.source || data.columns.length || article || detail">
          <div class="section-head">
            <strong>数据依据</strong>
            <a v-if="article" :href="article" target="_blank" rel="noopener noreferrer">
              国家能源局原文 <ArrowUpRight :size="14" aria-hidden="true" />
            </a>
            <a v-else-if="detail" :href="detail" @click="emit('close')">
              查看详情 <ArrowUpRight :size="14" aria-hidden="true" />
            </a>
          </div>
          <p class="note" v-if="data.source">{{ data.source }}</p>
          <div
            v-if="data.columns.length && data.rows.length"
            class="table-wrap"
            tabindex="0"
            role="region"
            aria-label="数据依据明细"
          >
            <table :aria-label="data.title">
              <thead>
                <tr>
                  <th v-for="(label, i) in data.columns" :key="i" scope="col">{{ label }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(row, i) in data.rows" :key="i">
                  <td v-for="(value, j) in row" :key="j">{{ value }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
        <button v-if="data.follow_up" class="follow" type="button" @click="fill(data.follow_up)">
          <span>接着问</span>{{ data.follow_up }}<ArrowUpRight :size="15" aria-hidden="true" />
        </button>
      </article>
      <section v-if="digest" class="examples">
        <h3>{{ data || loading || error ? '还可以问' : '试试这些问题' }}</h3>
        <div>
          <button v-for="item in examples" :key="item.text" type="button" @click="ask(item.text)">
            <component :is="item.icon" :size="17" aria-hidden="true" />
            {{ item.text }}
          </button>
        </div>
      </section>
    </div>
    <form @submit.prevent="ask(draft)">
      <textarea
        ref="input"
        id="askInput"
        v-model="draft"
        rows="2"
        maxlength="180"
        aria-label="向车市助手提问"
        placeholder="输入车型名称和想了解的问题…"
        @keydown.enter="onEnter"
      ></textarea>
      <div class="toolbar">
        <small>每次独立提问</small>
        <small class="push">{{ draft.length }} / 180</small>
        <button id="askSubmit" type="submit" class="primary" :disabled="!draft.trim() || !digest">
          提问 <ArrowUp :size="16" aria-hidden="true" />
        </button>
      </div>
    </form>
  </Modal>
</template>

<style scoped>
#localAssistant {
  width: min(710px, 94vw);
  --pad: clamp(14px, 3vw, 24px);
}
#localAssistant :deep(.modal-inner) {
  max-height: 88dvh;
  display: flex;
  flex-direction: column;
  padding: 0;
  background: linear-gradient(#eff5ff, white 145px);
}
#localAssistant :deep(.modal-inner > header) {
  margin: 0;
  padding: 15px var(--pad) 5px;
}
.scope,
.scope b,
.origin {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--blue);
  font-size: 12px;
}
.scope {
  padding: 0 var(--pad) 14px;
  flex-wrap: wrap;
  gap: 5px 13px;
  color: var(--muted);
}
.scope b {
  background: #e3ecff;
  padding: 3px 9px;
  border-radius: 20px;
  color: #224ebd;
}
.conversation {
  overflow-y: auto;
  overflow-anchor: none;
  overscroll-behavior: contain;
  padding: 6px var(--pad) 16px;
  overflow-wrap: anywhere;
}
.examples {
  margin-top: 20px;
}
.examples:first-child {
  margin-top: 0;
}
.examples h3,
.evidence {
  font-size: 13px;
}
.examples > div {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 9px;
  margin-top: 10px;
}
.examples button,
.follow {
  justify-content: flex-start;
  font-weight: 480;
  gap: 9px;
  padding: 13px;
  border-radius: 11px;
  text-align: left;
  white-space: normal;
}
.examples button {
  border-color: var(--line);
  box-shadow: var(--shadow);
}
.examples button:last-child:nth-child(odd) {
  grid-column: 1 / -1;
}
.examples svg,
.follow {
  color: var(--blue);
}
.question {
  width: fit-content;
  max-width: 90%;
  margin: 0 0 14px auto;
  padding: 9px 14px;
  border-radius: 14px 14px 4px;
  background: #e9f0ff;
  color: #203f83;
  white-space: pre-wrap;
}
#askResult {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 7px;
}
.origin {
  font-weight: 570;
}
.answer {
  line-height: 1.85;
  white-space: pre-wrap;
}
.evidence {
  margin-block: 6px;
}
.table-wrap {
  margin-top: 7px;
  max-height: 235px;
}
th,
td {
  padding: 8px 11px;
}
.follow {
  justify-self: start;
  padding: 8px 12px;
  background: #f4f8ff;
  border-color: #dee8ff;
}
.follow span {
  flex-shrink: 0;
  font-size: 12px;
  color: var(--muted);
}
form {
  margin: 3px var(--pad) var(--pad);
  padding: 12px;
  border: 1px solid #bacdf5;
  border-radius: 14px;
  box-shadow: 0 5px 20px #254cd00c;
}
form:focus-within {
  border-color: var(--blue);
  box-shadow: 0 0 0 3px #2959dc12;
}
#askInput {
  display: block;
  width: 100%;
  border: 0;
  box-shadow: none;
  resize: none;
  padding: 0;
  margin-bottom: 7px;
  font-size: 14px;
}
#askInput::placeholder {
  color: var(--muted);
}
@media (max-width: 620px) {
  .examples > div {
    grid-template-columns: minmax(0, 1fr);
    gap: 7px;
  }
  .examples button {
    padding: 11px;
  }
  th,
  td {
    padding: 7px 5px;
    font-size: 12px;
  }
  .follow {
    white-space: normal;
    text-align: left;
  }
  #askInput {
    font-size: 16px;
  }
  .scope {
    padding-bottom: 8px;
  }
  #askSubmit {
    padding-inline: 10px;
  }
}
</style>
