<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { download, query } from '../api'
import { dateTime, fmt, useAction, useLoad } from '../api/view'
import type { CatalogEntry, SpecDetail, SpecPage, UpdateSummary } from '../api/updates'
import Feedback from './Feedback.vue'
import Modal from './Modal.vue'

const props = defineProps<{
  stats: UpdateSummary['parameters']
  autohome: UpdateSummary['autohome']
  locked: boolean
  revision: number
}>()
const emit = defineEmits<{ run: [kind: string, params?: Record<string, unknown>] }>()
const base = '/api/update-center/autohome'
const { data, loading, error, load } = useLoad<{ filtered: number; items: SpecPage[] }>()
const { data: catalog, loading: looking, error: lookupError, load: lookup } = useLoad<CatalogEntry[]>()
const { data: detail, loading: reading, error: checkError, load: inspect, reset } = useLoad<SpecDetail>()
const { busy, problem, perform } = useAction()
const keyword = ref('')
const sid = ref('')
const name = ref('')
const status = ref('')
const selected = ref<number>()
const page = ref(1)
const size = 12
const pages = computed(() => Math.max(1, Math.ceil((data.value?.filtered || 0) / size)))
function search() {
  return lookup(base + '/search' + query({ q: keyword.value.trim() }))
}
async function refresh(n = page.value) {
  page.value = n
  await load(base + '/summary' + query({ q: name.value.trim(), status: status.value, page: n, size }))
  if (data.value && page.value > pages.value) await refresh(pages.value)
}
function show(id: number) {
  selected.value = id
  problem.value = ''
  return inspect(base + '/pages/' + id)
}
function exportTable(scope: string, filename: string, idx?: number) {
  return perform((signal) =>
    download(base + '/export' + query({ scope, idx }), filename + '.csv', signal),
  )
}
const route = useRoute()
watch(
  [() => props.revision, () => route.query.q],
  ([, filter], previous) => {
    if (filter !== previous?.[1]) {
      keyword.value = name.value = typeof filter === 'string' ? filter.trim().slice(0, 60) : ''
      page.value = 1
    }
    void refresh()
  },
  { immediate: true },
)

function closeDetails() {
  selected.value = undefined
  reset()
}
</script>

<template>
  <section class="panel stack">
    <header class="section-head">
      <h2>在售车系与配置</h2>
      <RouterLink to="/history">历史数据核验 →</RouterLink>
    </header>
    <p v-if="route.query.q && name === route.query.q" id="qualityFilter" class="notice">
      正在核对「{{ name }}」的配置快照。请结合厂商、编号和上市月确认依据。仅查询本地记录，未发起采集。
    </p>
    <dl class="facts">
      <div>
        <dt>车系目录 / 已核验</dt>
        <dd>{{ fmt(stats.catalog) }} / {{ fmt(stats.checked) }}</dd>
      </div>
      <div>
        <dt>在售配置已入库</dt>
        <dd>{{ fmt(autohome.approved_specs) }} 款</dd>
      </div>
      <div>
        <dt>隔离快照 / 异常配置</dt>
        <dd>{{ fmt(autohome.flagged_pages) }} / {{ fmt(stats.issues) }}</dd>
      </div>
      <div>
        <dt>基准配置规模</dt>
        <dd>{{ fmt(autohome.clean_rows) }} 行 × {{ fmt(autohome.clean_cols) }} 列</dd>
      </div>
    </dl>
    <div class="grid-2">
      <form class="toolbar" @submit.prevent="search">
        <label
          >搜索目录<input id="carSearch" v-model="keyword" placeholder="品牌、车系或编号" maxlength="60"
        /></label>
        <button id="carBtn" :disabled="looking">检索</button>
      </form>
      <form class="toolbar" @submit.prevent="emit('run', 'specs', { sid })">
        <label
          >指定车系编号<input
            id="carId"
            v-model.trim="sid"
            required
            pattern="[1-9][0-9]{0,6}"
            inputmode="numeric"
            placeholder="1 至 7 位正整数"
        /></label>
        <button id="captureCarBtn" class="primary" :disabled="locked || !sid">采集单个车系</button>
      </form>
    </div>
    <Feedback
      :loading="looking"
      :error="lookupError"
      :empty="catalog && !catalog.length"
      :on-retry="search"
    />
    <select v-if="catalog?.length" v-model="sid" id="carPick" aria-label="选择车系编号">
      <option value="">选择检索到的车系（{{ catalog.length }} 项）</option>
      <option v-for="r in catalog" :key="r.sid" :value="String(r.sid)">
        {{ r.name }} · #{{ r.sid }} · {{ r.brand }} {{ r.maker }} {{ r.price }}
      </option>
    </select>
    <div class="toolbar">
      <button id="batchSpecsBtn" :disabled="locked" @click="emit('run', 'specs', { limit: 15 })">
        小批采集 · 15 车系
      </button>
      <button id="syncCatalogBtn" :disabled="locked" @click="emit('run', 'catalog')">
        同步车系目录
      </button>
      <button id="sweepBtn" :disabled="locked" @click="emit('run', 'sweep')">
        全量轮查 · {{ fmt(stats.sweep_count) }} 个待查
      </button>
    </div>
    <details v-if="stats.errors.length">
      <summary>最近采集异常 · {{ stats.errors.length }} 项</summary>
      <p v-for="r in stats.errors" :key="r.sid">
        {{ dateTime(r.checked) }} · {{ r.name }} #{{ r.sid }} · {{ r.problem }}
      </p>
    </details>
  </section>
  <section class="panel stack">
    <header class="section-head">
      <h2>配置快照</h2>
      <div class="toolbar">
        <button :disabled="busy" @click="exportTable('validated', '基准与已入库配置')">
          导出基准与已入库配置
        </button>
        <button :disabled="busy" @click="exportTable('captured', '全部抓取参数')">导出全部抓取</button>
      </div>
    </header>
    <form class="toolbar" @submit.prevent="refresh(1)">
      <input id="specFilter" v-model="name" placeholder="车系或编号" aria-label="快照筛选" />
      <select id="specStatus" v-model="status" aria-label="快照状态">
        <option value="">全部状态</option>
        <option v-for="s in ['已入库', '部分入库', '仅对照', '异常隔离']" :key="s">{{ s }}</option>
      </select>
      <button id="specSearchBtn">筛选</button>
    </form>
    <p v-if="problem && !selected" class="error">{{ problem }}</p>
    <Feedback :loading="loading" :error="error" :empty="!data?.items.length" :on-retry="refresh" />
    <template v-if="data?.items.length">
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>车系</th>
              <th>编号</th>
              <th>状态</th>
              <th>配置</th>
              <th>入库</th>
              <th>基准同款</th>
              <th>异常</th>
              <th>采集时间</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="r in data.items" :key="r.id">
              <td>{{ r.name }}</td>
              <td>{{ r.sid }}</td>
              <td>
                <span :class="['tag', r.issue ? 'warn' : 'good']">{{ r.status }}</span>
              </td>
              <td>{{ r.total }}</td>
              <td>{{ r.added }}</td>
              <td>{{ r.matched }}</td>
              <td>{{ r.issue }}</td>
              <td>{{ dateTime(r.ts) }}</td>
              <td><button @click="show(r.id)">查看配置</button></td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="toolbar">
        <small>共 {{ data.filtered }} 条 · 第 {{ page }} / {{ pages }} 页</small>
        <button class="push" :disabled="page <= 1" @click="refresh(page - 1)">上一页</button>
        <button :disabled="page >= pages" @click="refresh(page + 1)">下一页</button>
      </div>
    </template>
    <Modal
      v-if="selected"
      :title="'配置快照 #' + selected + ' · ' + (detail?.name || '')"
      @close="closeDetails"
    >
      <Feedback :loading="reading" :error="checkError" :on-retry="() => show(selected!)" />
      <div v-if="detail" class="stack">
        <div class="toolbar">
          <span class="tag">{{ detail.status }}</span>
          <small>车系 #{{ detail.sid }} · {{ dateTime(detail.ts) }}</small>
          <button class="push" :disabled="busy" @click="exportTable('page', detail.name, selected)">
            导出本页
          </button>
        </div>
        <p class="notice">{{ detail.note }}</p>
        <details>
          <summary>配置快照校验信息</summary>
          <code>SHA-256 · {{ detail.sha256 }}</code>
        </details>
        <p class="error" v-if="problem">{{ problem }}</p>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>款型 / 参数对照</th>
                <th>编号</th>
                <th>判定</th>
                <th>指导价</th>
                <th>能源类型</th>
                <th>上市时间</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(r, i) in detail.items" :key="i">
                <td class="wrap">
                  {{ r.fields.车型 }}
                  <details v-if="r.result.fields?.length">
                    <summary>相同 {{ r.result.equal }} · 不同 {{ r.result.diff }}</summary>
                    <div class="table-wrap" style="max-height: 265px">
                      <table>
                        <thead>
                          <tr>
                            <th>字段</th>
                            <th>基准配置</th>
                            <th>网页</th>
                            <th>判定</th>
                          </tr>
                        </thead>
                        <tbody>
                          <tr v-for="f in r.result.fields" :key="f[0]">
                            <td v-for="(value, k) in f" :key="k">{{ value || '—' }}</td>
                          </tr>
                        </tbody>
                      </table>
                    </div>
                  </details>
                </td>
                <td>{{ r.spec_id }}</td>
                <td>{{ r.result.status }}</td>
                <td>{{ r.fields.官方指导价 || '—' }}</td>
                <td>{{ r.fields.能源类型 || '—' }}</td>
                <td>{{ r.fields.上市时间 || '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </Modal>
  </section>
</template>
