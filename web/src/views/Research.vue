<script setup lang="ts">
import { computed, onMounted, onScopeDispose, reactive, ref, shallowRef, watch } from 'vue'
import { BatteryCharging, ChartLine, Play, Save } from '@lucide/vue'
import { api, post, message, query } from '../api'
import { fmt } from '../api/view'
import { useSession } from '../stores/session'
import MonthlyEvidence from '../components/MonthlyEvidence.vue'
import LineChart from '../components/LineChart.vue'
import ResearchComparison from '../components/ResearchComparison.vue'
import ResearchMetrics from '../components/ResearchMetrics.vue'
import ScoreTable from '../components/ScoreTable.vue'
import { versionTitle, monthLabel } from '../api/terms'
import { researchLabel, type Overview, type Release, type Result } from '../api/research'

defineOptions({ name: 'ResearchView' })

type Mode = 'rolling' | 'battery' | 'multi' | 'scenario' | 'metrics'
type Archive = Overview & { version_digest: string }
type Preview = Result & { parameters: { scenario_available?: string | null } }
const session = useSession()
const mode = ref<Mode>('rolling')
const battery = computed(() => mode.value === 'battery')
const release = ref<number | null>(null)
const archive = shallowRef<Archive>()
const selected = ref('')
const available = computed(() => archive.value?.books.filter((b) => b.kind === mode.value) || [])
const book = computed(() => available.value.find((b) => b.key === selected.value))
const opts = reactive({ gate: 0.25, cutoff: '', change: 0, horizon: 6, method: 3 })
const informationDay = ref('')
const cutoffs = computed(() => {
  const b = book.value
  if (b?.kind !== 'battery') return []
  const blocked = informationDay.value && b.months.find((m) => m.available > informationDay.value)
  return b.cutoffs.filter((m) => !blocked || m < blocked.month)
})
const fetchForm = reactive({ domain: 'battery', month: '', url: '' })
const result = shallowRef<Preview>()
const group = ref(0)
const busy = ref(false)
const error = ref('')
const rows = computed(() => result.value?.series || [])
const maxRange = computed(() =>
  Math.max(0.001, ...(result.value?.vehicles || []).map((v) => v.high || 0)),
)
const liftCount = computed(
  () =>
    points.value.filter((r) => {
      const one = r['销量回归']
      const two = r['特征修正']
      return typeof one === 'number' && typeof two === 'number' && Math.abs(one - two) > 1e-6
    }).length,
)
const series = computed(() => {
  const fields = battery.value
    ? ([
        ['actual', '实绩'],
        ['forecast', '全国装车预测'],
      ] as const)
    : ([
        ['actual', '实绩'],
        ['stage_one', '销量回归'],
        ['stage_two', '特征修正'],
        ['teacher_one', '对照销量预测'],
        ['teacher_two', '对照修正预测'],
      ] as const)
  return fields.map(([key, name], i) => ({
    name,
    values: rows.value.map((r) => r[key] ?? null),
    dash: i >= 3 || (battery.value && i === 1),
  }))
})
const scoreRows = computed(() => result.value?.scores.filter((s) => s.horizon === group.value) || [])
const points = computed(
  () => result.value?.details.filter((s) => !group.value || s.horizon === group.value) || [],
)
const origins = computed(() => new Set(points.value.map((r) => r.origin)).size)
const targets = computed(() => new Set(points.value.map((r) => r.month)).size)
const unit = computed(() => (battery.value ? 'GWh' : '辆'))
const safe = (url: string | null): url is string => !!url && /^https?:\/\/[^/\s]+/i.test(url)
const prediction = (value: number | string) => (typeof value === 'number' ? fmt(value) : '—')
let seq = 0
const controller = new AbortController()
onScopeDispose(() => {
  seq++
  controller.abort()
})
async function runTask(action: (id: number) => Promise<void>) {
  const id = ++seq
  busy.value = true
  error.value = ''
  try {
    await action(id)
  } catch (e) {
    if (id === seq) error.value = message(e)
  } finally {
    if (id === seq) busy.value = false
  }
}
async function load(id: number) {
  result.value = undefined
  archive.value = undefined
  const data = await api<Archive>('/api/research/overview' + query({ release_id: release.value }), {
    signal: controller.signal,
  })
  if (id !== seq) return
  archive.value = data
  if (!book.value) selected.value = available.value[0]?.key || ''
}
function reload() {
  return runTask(load)
}
function switchTab(key: Mode) {
  mode.value = key
  selected.value = available.value[0]?.key || ''
  error.value = ''
}
watch(
  book,
  (b) => {
    if (b?.kind === 'battery') opts.cutoff = cutoffs.value.at(-1) || ''
    result.value = undefined
  },
  { flush: 'sync' },
)
watch(
  opts,
  () => {
    result.value = undefined
  },
  { flush: 'sync' },
)
watch(informationDay, () => {
  opts.cutoff = cutoffs.value.at(-1) || ''
  result.value = undefined
})
onMounted(reload)
function calculate(save: boolean) {
  return runTask(async (id) => {
    const { gate, ...power } = opts
    const response = await post<Preview>('/api/research/' + mode.value, {
      book: selected.value,
      release_id: release.value,
      expected_digest: archive.value?.version_digest,
      expected_supplement: archive.value?.digest,
      save,
      ...(battery.value ? { ...power, information_date: informationDay.value || null } : { gate }),
    })
    if (id !== seq) return
    group.value = 0
    result.value = response
    if (save && !response.id) throw new Error('服务器未确认保存，请在报告中心核对。')
    if (save) session.notify('已保存实验 #' + response.id, 'success')
  })
}
function collect(remote: boolean) {
  return runTask(async (id) => {
    const data = remote
      ? await post<Release>('/api/research/collect', { ...fetchForm, base_id: release.value })
      : await post<Release>('/api/research/sync')
    if (id !== seq) return
    session.notify(data.message, 'success')
    release.value = data.release_id
    await load(id)
  })
}

function reloadBundled() {
  release.value = null
  reload()
}
</script>

<template>
  <div class="stack">
    <div class="section-head">
      <div class="toolbar">
        <button
          :aria-pressed="mode === 'rolling'"
          :class="{ primary: mode === 'rolling' }"
          :disabled="busy"
          @click="switchTab('rolling')"
        >
          <ChartLine :size="16" />车型两阶段预测
        </button>
        <button
          :aria-pressed="mode === 'multi'"
          :class="{ primary: mode === 'multi' }"
          :disabled="busy"
          @click="switchTab('multi')"
        >
          多车型预测对比
        </button>
        <button
          :aria-pressed="battery"
          :class="{ primary: battery }"
          :disabled="busy"
          @click="switchTab('battery')"
        >
          <BatteryCharging :size="17" />动力电池需求预测
        </button>
        <button
          :aria-pressed="mode === 'scenario'"
          :class="{ primary: mode === 'scenario' }"
          :disabled="busy"
          @click="switchTab('scenario')"
        >
          电池需求情景
        </button>
        <button
          :aria-pressed="mode === 'metrics'"
          :class="{ primary: mode === 'metrics' }"
          :disabled="busy"
          @click="switchTab('metrics')"
        >
          实验指标对比
        </button>
      </div>
      <label v-if="mode !== 'metrics'"
        >补充资料<select v-model="release" :disabled="busy" @change="reload">
          <option :value="null">基准补充资料</option>
          <option v-for="r in archive?.releases" :key="r.id" :value="r.id">
            #{{ r.id }} · {{ r.created }} · {{ r.actor }}
          </option>
        </select></label
      >
    </div>
    <div v-if="error" role="alert" class="notice error">
      {{ error }}
      <button v-if="!archive" @click="reloadBundled">重新加载基准资料</button>
      <button v-else :disabled="busy" @click="reload">重新加载研究档案</button>
    </div>
    <p v-if="busy" aria-live="polite" class="muted">正在核对资料和计算结果…</p>
    <ResearchMetrics v-if="mode === 'metrics'" />
    <ResearchComparison
      v-else-if="archive && (mode === 'multi' || mode === 'scenario')"
      :key="mode"
      :archive="archive"
      :release-id="release"
      :mode="mode"
    />
    <template v-else-if="archive && book">
      <h2 v-if="!battery">四车滚动回测<small>销量回归与特征修正</small></h2>
      <form class="panel stack" @submit.prevent="calculate(false)">
        <div class="toolbar">
          <label
            >研究档案<select v-model="selected" :disabled="busy">
              <option v-for="b in available" :key="b.key" :value="b.key">
                {{ b.kind === 'rolling' ? b.vehicle : '全国动力电池' }} ·
                {{ b.builtin ? '基准样本' : '档案 #' + b.archive_id }}
              </option>
            </select></label
          >
          <template v-if="battery">
            <label>信息日（选填）<input type="date" v-model="informationDay" :disabled="busy" /></label>
            <label
              >训练截止<select required v-model="opts.cutoff" :disabled="busy">
                <option v-for="m in cutoffs" :key="m" :value="m">{{ monthLabel(m) }}</option>
              </select></label
            >
            <label
              >全国基准<select v-model="opts.method" :disabled="busy">
                <option v-for="(name, i) in archive.methods" :value="i" :key="name">{{ name }}</option>
              </select></label
            >
            <label
              >预测月数<input
                type="number"
                v-model.number="opts.horizon"
                min="1"
                max="12"
                required
                :disabled="busy"
            /></label>
            <label
              >乘用车销量变化 (%)<input
                type="number"
                v-model.number="opts.change"
                min="-100"
                max="200"
                step="any"
                required
                :disabled="busy"
            /></label>
          </template>
          <label v-else
            >特征修正系数<input
              type="number"
              v-model.number="opts.gate"
              min="0"
              max="1"
              step="any"
              required
              :disabled="busy"
          /></label>
          <button class="primary" type="submit" :disabled="busy || (battery && !opts.cutoff)">
            <Play :size="15" />运行预览
          </button>
          <button type="button" :disabled="busy || !result || !!result.id" @click="calculate(true)">
            <Save :size="15" />保存实验
          </button>
          <RouterLink v-if="result?.id" :to="'/reports?id=' + result.id"
            >查看报告 #{{ result.id }} ↗</RouterLink
          >
        </div>
        <p v-if="book.kind === 'battery' && cutoffs.at(-1) !== book.months.at(-1)?.month" class="notice">
          只能选择有连续 30 个月装车量、未发现装车冲突且符合信息日的月份。
        </p>
        <p class="muted">
          {{
            battery
              ? '选择较早的截止月，可与后续装车实绩对照。填写信息日可限制装车训练数据，未知发布日期按次月末估计。'
              : '初始训练期为 18 个月，样本截止于 ' +
                book.cutoff +
                '。系数为 0 时关闭外部特征，后续实绩仅供对照。'
          }}
          保存实验时会按当前条件重新计算并保留输入数据。
        </p>
      </form>
      <div class="kpis" v-if="book.kind === 'rolling'">
        <div class="kpi">
          <span>样本实绩</span><b>{{ book.count }} 个月</b><small>{{ book.maker }}</small>
        </div>
        <div class="kpi">
          <span>与市场销量一致</span><b>{{ book.matched }} / {{ book.count }}</b
          ><small>{{ versionTitle(archive.version_key) }}</small>
        </div>
        <div class="kpi">
          <span>已发现冲突</span><b>{{ book.conflicts }}</b
          ><small>未覆盖月份独立标注</small>
        </div>
        <div class="kpi">
          <span>独立预测期</span><b>{{ book.forecasts }} 个月</b><small>{{ book.time_range }}</small>
        </div>
      </div>
      <div class="kpis" v-else>
        <div class="kpi">
          <span>样本月份</span><b>{{ book.count }}</b
          ><small>{{ book.time_range }}</small>
        </div>
        <div class="kpi">
          <span>缺少装车来源链接</span><b>{{ book.gaps }} 个月</b><small>仅统计原始样本</small>
        </div>
        <div class="kpi">
          <span>已提供装车来源链接</span><b>{{ book.verified }} / {{ book.months.length }}</b
          ><small>含新增月份</small>
        </div>
        <div class="kpi">
          <span>批发动力结构完整</span><b>{{ book.full_structure }} 个月</b
          ><small>纯电、插混、增程分列</small>
        </div>
      </div>
      <template v-if="result">
        <section class="panel stack">
          <div class="section-head">
            <h2>{{ battery ? '全国动力电池装车量' : '销量预测与对照结果' }}</h2>
            <span class="tag">截至 {{ result.as_of }} · {{ unit }}</span>
          </div>
          <LineChart :labels="rows.map((r) => r.month)" :series="series" :unit="unit" />
          <p class="muted">{{ result.protocol }}</p>
          <p v-if="battery" class="notice">
            <template v-if="result.parameters.capacity_basis">
              乘用车情景固定使用 {{ result.parameters.capacity_basis }} 的结构和单车容量，销量调整
              {{ opts.change }}%。 两组数据按
              {{ result.parameters.scenario_available }} 起可用处理。折算电量不与全国装车量相加。
            </template>
            <template v-else>所选信息范围内缺少完整结构和容量，乘用车情景暂不可计算。</template>
          </p>
          <p v-else class="muted">
            历史曲线按月回测，样本外逐月递推。对照预测取自研究档案，外部实绩仅用于验证。
          </p>
          <div class="table-wrap series">
            <table>
              <thead>
                <tr>
                  <th>月份</th>
                  <th>区间</th>
                  <th>实绩（含后到）</th>
                  <template v-if="battery"
                    ><th>全国预测</th>
                    <th>乘用车折算</th>
                    <th>容量依据</th></template
                  >
                  <template v-else
                    ><th>对照销量预测</th>
                    <th>对照修正预测</th>
                    <th>销量回归</th>
                    <th>特征修正</th>
                    <th>对账</th></template
                  >
                </tr>
              </thead>
              <tbody>
                <tr v-for="r in [...rows].reverse()" :key="r.month">
                  <td>{{ r.month }}</td>
                  <td>{{ r.future ? '样本外' : '历史' }}</td>
                  <td>{{ fmt(r.actual) }}</td>
                  <template v-if="battery"
                    ><td>{{ fmt(r.forecast) }}</td>
                    <td>{{ fmt(r.passenger_gwh, 5) }}</td>
                    <td>{{ r.basis || '—' }}</td></template
                  >
                  <template v-else
                    ><td>{{ fmt(r.teacher_one, 1) }}</td>
                    <td>{{ fmt(r.teacher_two, 1) }}</td>
                    <td>{{ fmt(r.stage_one, 1) }}</td>
                    <td>{{ fmt(r.stage_two, 1) }}</td>
                    <td>{{ researchLabel(r.source || '—') }}</td></template
                  >
                </tr>
              </tbody>
            </table>
          </div>
        </section>
        <section class="panel stack">
          <div class="section-head">
            <h2>滚动误差 · {{ unit }}</h2>
            <label
              >预测窗口<select v-model="group">
                <option v-for="h in [0, 1, 3, 6]" :key="h" :value="h">
                  {{ h ? h + ' 个月' : '全部完整路径' }}
                </option>
              </select></label
            >
          </div>
          <ScoreTable :rows="scoreRows" />
          <p class="muted">
            {{ origins }} 个预测起点，覆盖 {{ targets }} 个目标月，共
            {{ points.length }}
            个误差点。每条完整路径的每一步计一次，相同月份可以重复。偏差为预测减实绩。综合分 = WAPE +
            sMAPE + 0.2 × MASE，百分比按小数参与计算，越小越好。
          </p>
          <details>
            <summary>各起点预测明细（{{ points.length }} 点）</summary>
            <div class="table-wrap series">
              <table>
                <thead>
                  <tr>
                    <th>起点</th>
                    <th>窗口</th>
                    <th>步长</th>
                    <th>月份</th>
                    <th>实绩</th>
                    <th v-for="r in scoreRows" :key="r.name">{{ r.name }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="p in points" :key="[p.origin, p.horizon, p.step].join('-')">
                    <td>{{ p.origin }}</td>
                    <td>{{ p.horizon }}</td>
                    <td>{{ p.step }}</td>
                    <td>{{ p.month }}</td>
                    <td>{{ fmt(p.actual) }}</td>
                    <td v-for="r in scoreRows" :key="r.name">{{ prediction(p[r.name]) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </details>
          <details v-if="!battery">
            <summary>对照模型指标</summary>
            <ScoreTable :rows="result.reference || []" />
          </details>
          <h3>样本外已有实绩的月份</h3>
          <ScoreTable v-if="result.later.some((r) => r.count)" :rows="result.later" />
          <p v-else class="muted">当前截止月之后暂无实绩可评分。</p>
          <p v-if="!battery" class="muted">
            候选信号共 {{ result.events?.length }} 条，按记录月份滞后使用。所选窗口的 {{ points.length }}
            个回测点中有
            {{ liftCount }}
            个预测值因修正发生变化。特征不足时，修正前后的预测可能重合。未经逐日发布验证的信号仅作回顾性分析。
          </p>
          <details v-if="!battery && result.events?.length">
            <summary>特征与可用月份</summary>
            <div v-for="(event, i) in result.events" :key="i" class="event">
              {{ event.available }} · {{ researchLabel(event.kind) }} · {{ fmt(event.value, 5) }}
              <a v-if="safe(event.url)" :href="event.url" target="_blank" rel="noopener noreferrer"
                >来源 ↗</a
              >
            </div>
          </details>
        </section>
        <section v-if="battery" class="panel stack">
          <h2>乘用车批发量折算 · GWh</h2>
          <LineChart
            :labels="rows.map((r) => r.month)"
            :series="[
              {
                name: '历史折算',
                values: rows.map((r) => (r.future ? null : (r.passenger_gwh ?? null))),
              },
              {
                name: '固定结构情景',
                dash: true,
                values: rows.map((r) => (r.future ? (r.passenger_gwh ?? null) : null)),
              },
            ]"
            unit="GWh"
          />
          <p class="muted">
            各动力类型的万辆数乘以单车 kWh 后相加，再除以 100。空档表示分项不齐或统计口径无法拆分。
          </p>
        </section>
        <section v-if="battery" class="panel stack">
          <h2>四车样本 · 可匹配配置区间</h2>
          <p class="muted">
            取截止月内最近可用销量，按当时已上市配置的容量上下界折算。缺少配置销量份额和退市记录，不能当作实际装车量。
          </p>
          <details v-for="v in result.vehicles" :key="v.vehicle">
            <summary>
              {{ v.vehicle }} · {{ v.month }} · {{ fmt(v.sales) }} 辆 · {{ fmt(v.low, 5) }} 至
              {{ fmt(v.high, 5) }} GWh（{{ v.configs.length }} 个配置）
              <span v-if="v.low != null && v.high != null" class="interval"
                ><span
                  :style="{
                    left: (100 * v.low) / maxRange + '%',
                    width: (100 * (v.high - v.low)) / maxRange + '%',
                  }"
              /></span>
            </summary>
            <div class="table-wrap series">
              <table>
                <thead>
                  <tr>
                    <th>配置表行号</th>
                    <th>车型配置</th>
                    <th>能源类型</th>
                    <th>上市月</th>
                    <th>容量 kWh</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="c in v.configs" :key="c.row">
                    <td>{{ c.row }}</td>
                    <td>{{ c.name }}</td>
                    <td>{{ c.energy }}</td>
                    <td>{{ c.start }}</td>
                    <td>{{ c.kwh }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </details>
          <p v-if="!result.vehicles?.length" class="muted">没有匹配的销量或配置资料。</p>
        </section>
      </template>
      <MonthlyEvidence v-if="book.kind === 'battery'" :months="book.months" />
      <section v-else class="panel stack">
        <h2>逐月对账 · {{ book.vehicle }}</h2>
        <div class="table-wrap series">
          <table>
            <thead>
              <tr>
                <th>月份</th>
                <th>预测结果行号</th>
                <th>样本实绩</th>
                <th>市场销量</th>
                <th>外部销量</th>
                <th>核验状态</th>
                <th>外部发布日期</th>
                <th>年累计复算 / 公布</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in [...book.checks].reverse()" :key="r.month">
                <td>{{ r.month }}</td>
                <td>{{ r.row }}</td>
                <td>{{ fmt(r.teacher) }}</td>
                <td>{{ fmt(r.project) }}</td>
                <td>
                  <a v-if="safe(r.source)" :href="r.source" target="_blank" rel="noopener noreferrer"
                    >{{ fmt(r.external) }} ↗</a
                  ><span v-else>{{ fmt(r.external) }}</span>
                </td>
                <td>{{ researchLabel(r.status) }}</td>
                <td>{{ r.published || '—' }}</td>
                <td>{{ fmt(r.reconstructed) }} / {{ fmt(r.year_total) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <details>
          <summary>特征说明与来源（{{ book.features.length }} 条）</summary>
          <div v-for="f in book.features" :key="f.row" class="event">
            第 {{ f.row }} 行 · {{ f.month }} · {{ f.description }}
            <a v-if="safe(f.url)" :href="f.url" target="_blank" rel="noopener noreferrer">原始链接 ↗</a>
            <p class="muted">{{ f.note }}</p>
          </div>
        </details>
      </section>
      <section class="panel stack">
        <h2>研究档案与补充资料</h2>
        <p>
          截至 {{ archive.checked }}，已收录
          {{ archive.supplement_count }}
          条补充记录。补充资料按批次保存，仅用于研究核验。可在数据资产页提交修订资料。
        </p>
        <details v-if="session.analyst" class="hash">
          <summary>实验复现信息</summary>
          <p>
            研究档案校验值 · <code>{{ book.key }}</code>
          </p>
          <p>
            补充资料校验值 · <code>{{ archive.digest }}</code>
          </p>
        </details>
        <div class="toolbar">
          <RouterLink to="/datasets">数据资产 ↗</RouterLink
          ><button v-if="session.admin" :disabled="busy" @click="collect(false)">归档补充资料</button>
        </div>
        <details v-if="session.admin">
          <summary>从公开月报新建候选批次</summary>
          <p class="muted">
            在所选版本上补采单月。支持 NE
            时代、第一财经的装车月报，汽车流通协会的乘用车分析和工信部的产销月报。提交前核对月份与口径，失败后可在数据采集任务中重试。
          </p>
          <form class="toolbar" @submit.prevent="collect(true)">
            <label
              >数据类别<select v-model="fetchForm.domain">
                <option value="battery">装车量</option>
                <option value="structure">乘用车批发与结构</option>
                <option value="industry">全行业产销</option>
              </select></label
            >
            <label>观测月份<input v-model="fetchForm.month" type="month" required /></label>
            <label class="grow"
              >月报原文<input
                v-model.trim="fetchForm.url"
                type="url"
                required
                maxlength="300"
                placeholder="https://"
            /></label>
            <button :disabled="busy">采集并核验</button>
          </form>
        </details>
      </section>
    </template>
  </div>
</template>
<style scoped>
.series {
  max-height: 350px;
}
.interval {
  display: block;
  background: #edf2fa;
  height: 7px;
  border-radius: 6px;
  margin-top: 10px;
  position: relative;
}
.interval > span {
  position: absolute;
  display: block;
  min-width: 2px;
  height: 100%;
  background: #06836b;
  border-radius: 6px;
}
.hash,
.event {
  overflow-wrap: anywhere;
}
.event {
  margin-top: 12px;
}
.grow {
  flex: 1 1 260px;
}
label {
  max-width: 100%;
}
input[type='number'] {
  width: 110px;
}
</style>
