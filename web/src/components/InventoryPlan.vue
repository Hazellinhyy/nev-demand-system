<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { Calculator, Download } from '@lucide/vue'
import { ApiError, message } from '../api'
import {
  calculateInventory,
  exportInventory,
  invalidQuantity,
  parseMonthlyPlan,
  type InventoryInput,
} from '../api/inventory'
import type { Prediction } from '../api/prediction'
import { versionTitle } from '../api/terms'
import { fmt, useLoad } from '../api/view'
import { useSession } from '../stores/session'
import Feedback from './Feedback.vue'

const props = defineProps<{ runId: number; forecast: Prediction }>()
const session = useSession()
const expanded = ref(false)
const openingMonth = ref<HTMLSelectElement>()
const months = props.forecast.forecast_labels
const beijingMonth = () =>
  new Date().toLocaleDateString('sv-SE', { timeZone: 'Asia/Shanghai' }).slice(0, 7)
function blank() {
  const today = beijingMonth()
  return {
    start: months.find((month) => month > today) ?? months[0],
    stock: '',
    target: '',
    lead: '',
    share: '',
    rows: months.map((month, i) => ({
      month,
      market: props.forecast.forecast_values[i],
      incoming: '',
      demand: '',
    })),
  }
}
const form = ref(blank())
const rows = computed(() => form.value.rows.slice(months.indexOf(form.value.start)))
const validation = ref<{ field: string; message: string }>()
const changed = ref(false)
const pasted = ref('')
const pasteError = ref('')
const pasteStatus = ref('')
const {
  data: plan,
  load,
  reset,
  error,
  loading,
} = useLoad<Awaited<ReturnType<typeof calculateInventory>>>()
const { load: save, reset: clearExport, error: exportError, loading: exporting } = useLoad<void>()
const result = computed(() => plan.value?.result)
const currentMonth = computed(() => result.value?.current_month ?? beijingMonth())
const cutoff = computed(() => result.value?.market_cutoff ?? session.cutoff)
const replay = computed(
  () => form.value.start < currentMonth.value || (!!cutoff.value && form.value.start <= cutoff.value),
)
const versionChanged = computed(() => {
  const digest =
    session.versions?.[session.version === 'extended' ? 'extended_digest' : 'baseline_digest']
  return result.value?.version_changed ?? (!!digest && props.forecast.version_digest !== digest)
})
const tooLate = computed(() => Number(form.value.lead) >= rows.value.length)

// 试算及文件使用同一份已提交输入。任何编辑、切版或重新发布都会取消旧请求。
watch(
  [form, () => session.version, () => session.revision],
  () => {
    if (plan.value || loading.value || exporting.value) changed.value = true
    validation.value = undefined
    pasteStatus.value = ''
    reset()
    clearExport()
  },
  { deep: true, flush: 'sync' },
)

function clear() {
  form.value = blank()
  discardPaste()
  changed.value = false
  openingMonth.value?.focus()
}
function discardPaste() {
  pasted.value = ''
  pasteError.value = ''
  pasteStatus.value = ''
}
function applyPaste() {
  try {
    const values = parseMonthlyPlan(
      pasted.value,
      rows.value.map((row) => row.month),
    )
    const byMonth = new Map(values.map((v) => [v.month, v]))
    form.value.rows = form.value.rows.map((row) => ({ ...row, ...byMonth.get(row.month) }))
    discardPaste()
    pasteStatus.value = `已按月份应用 ${values.length} 行计划。`
  } catch (e) {
    pasteError.value = message(e) + ' 原计划未改动。'
  }
}
function fillIncoming() {
  for (const row of rows.value) if (!row.incoming) row.incoming = '0'
}
function field(id: string) {
  const invalid = id === validation.value?.field
  return { id, 'aria-invalid': invalid, 'aria-describedby': invalid ? 'inventoryError' : undefined }
}
function validate() {
  const f = form.value
  const units = '请填 0 至 100000000 的整数'
  if (invalidQuantity(f.stock)) return { field: 'openingStock', message: '期初可售库存' + units }
  if (invalidQuantity(f.target)) return { field: 'targetStock', message: '月末目标库存' + units }
  if (!/^\d+$/.test(f.lead) || Number(f.lead) > 12)
    return { field: 'leadMonths', message: '订货提前期请填 0 至 12 的整数' }
  if (
    f.share &&
    (!/^(?:\d+|\d*\.\d{1,6})$/.test(f.share) || Number(f.share) <= 0 || Number(f.share) > 100)
  )
    return { field: 'sharePercent', message: '门店份额应大于 0 且不超过 100，最多保留 6 位小数' }
  for (const row of rows.value) {
    if (invalidQuantity(row.incoming))
      return { field: 'incoming-' + row.month, message: row.month + ' 确定到货' + units }
    if (!row.demand && !f.share)
      return {
        field: 'demand-' + row.month,
        message: row.month + ' 请手填门店需求，或填写门店份额用于估算',
      }
    if (row.demand && invalidQuantity(row.demand))
      return { field: 'demand-' + row.month, message: row.month + ' 门店需求' + units }
  }
}
async function calculate() {
  if (loading.value || exporting.value || pasted.value) return
  validation.value = validate()
  if (validation.value) {
    const id = validation.value.field
    await nextTick()
    document.getElementById(id)?.focus()
    return
  }
  const f = form.value
  const input: InventoryInput = {
    expected_digest: props.forecast.version_digest,
    opening_month: f.start,
    opening_stock: Number(f.stock),
    target_stock: Number(f.target),
    lead_months: Number(f.lead),
    share_percent: f.share ? Number(f.share) : null,
    months: rows.value.map(({ month, incoming, demand }) => ({
      month,
      incoming: Number(incoming),
      demand: demand ? Number(demand) : null,
    })),
  }
  changed.value = false
  clearExport()
  await load((signal) => calculateInventory(props.runId, input, signal))
}
function downloadPlan() {
  const snapshot = plan.value
  if (!snapshot || exporting.value || pasted.value) return
  void save(async (signal) => {
    try {
      await exportInventory(snapshot, signal)
    } catch (e) {
      if (!signal.aborted && e instanceof ApiError && e.status === 409) reset()
      throw e
    }
  })
}
</script>

<template>
  <section id="inventoryPlan" aria-labelledby="inventoryHeading" class="stack">
    <header class="section-head">
      <div>
        <h3 id="inventoryHeading">经销商库存试算</h3>
        <p class="muted">用门店计划估算缺车、补货量和下单月份。仅供试算，不会自动下单。</p>
      </div>
      <button
        type="button"
        aria-controls="inventoryForm"
        :aria-expanded="expanded"
        @click="expanded = !expanded"
      >
        <Calculator :size="16" />{{ expanded ? '收起试算' : '展开试算' }}
      </button>
    </header>
    <form
      id="inventoryForm"
      v-show="expanded"
      class="stack"
      autocomplete="off"
      novalidate
      @submit.prevent="calculate"
    >
      <p class="notice">
        按<strong>{{ form.start }} 月初</strong>的库存和计划推演，{{
          versionTitle(session.version)
        }}市场数据截至 {{ cutoff || '暂未取得' }}。
        <strong v-if="replay">历史回放。所选月份已过或已有市场记录，过期的下单建议仅供复盘。</strong>
        <strong v-if="form.start === currentMonth"
          >当前月已开始，请用月初库存，不能直接填今天的余量。</strong
        >
        <span v-if="versionChanged">当前版本与归档版本不同，试算仍用原报告的市场预测。</span>
      </p>
      <div class="inputs">
        <label
          >试算起月
          <select id="openingMonth" ref="openingMonth" v-model="form.start" @change="form.stock = ''">
            <option v-for="month in months" :key="month">{{ month }}</option>
          </select>
        </label>
        <label
          >期初可售（辆）<input
            v-bind="field('openingStock')"
            v-model.trim="form.stock"
            inputmode="numeric"
            required
        /></label>
        <label
          >月末目标（辆）<input
            v-bind="field('targetStock')"
            v-model.trim="form.target"
            inputmode="numeric"
            required
        /></label>
        <label
          >提前期（月）<input
            v-bind="field('leadMonths')"
            v-model.trim="form.lead"
            inputmode="numeric"
            placeholder="0 至 12"
            required
        /></label>
        <label
          >门店份额（%）<input
            v-bind="field('sharePercent')"
            v-model.trim="form.share"
            inputmode="decimal"
            placeholder="选填"
        /></label>
      </div>
      <p class="muted">
        市场预测为归档模型估计，不代表门店销量。手填需求优先，留空则按市场预测乘门店份额四舍五入到辆。
        提前期指下单到到货的月数。切换起月后需重填期初库存。
      </p>
      <div class="toolbar">
        <strong>月度计划（辆）</strong>
        <button class="push" type="button" @click="fillIncoming">空白到货填 0</button>
      </div>
      <details class="paste">
        <summary>从 Excel 粘贴月度计划</summary>
        <div class="stack">
          <p id="pasteHint" class="muted">
            复制三列「月份、确定到货、门店需求」，可带此表头。月份格式为
            YYYY-MM，每月一行，可乱序。空白需求按份额估算。仅在本机解析，应用后替换所选月份的计划。
          </p>
          <textarea
            id="inventoryPaste"
            v-model="pasted"
            rows="4"
            spellcheck="false"
            aria-label="待应用的月度计划"
            :aria-invalid="!!pasteError"
            :aria-describedby="pasteError ? 'pasteHint pasteError' : 'pasteHint'"
            @input="pasteError = pasteStatus = ''"
          ></textarea>
          <div class="toolbar">
            <button type="button" :disabled="!pasted" @click="applyPaste">应用粘贴内容</button>
            <button type="button" v-if="pasted" @click="discardPaste">放弃粘贴</button>
            <span v-if="pasteStatus" role="status">{{ pasteStatus }}</span>
          </div>
          <p v-if="pasteError" id="pasteError" role="alert" class="error">{{ pasteError }}</p>
        </div>
      </details>
      <table class="schedule" aria-label="门店月度到货与需求计划">
        <thead>
          <tr>
            <th>月份 / 市场预测</th>
            <th>确定到货</th>
            <th>手填需求</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="row.month">
            <th scope="row">
              {{ row.month }} <small>{{ fmt(row.market) }} 辆</small>
            </th>
            <td>
              <input
                v-bind="field('incoming-' + row.month)"
                :aria-label="row.month + ' 确定到货（辆）'"
                v-model.trim="row.incoming"
                inputmode="numeric"
                required
              />
            </td>
            <td>
              <input
                v-bind="field('demand-' + row.month)"
                :aria-label="row.month + ' 手填需求（辆）'"
                v-model.trim="row.demand"
                inputmode="numeric"
                :required="!form.share"
                :placeholder="form.share ? '份额估算' : '填需求'"
              />
            </td>
          </tr>
        </tbody>
      </table>
      <small
        >仅填当月销售前已确定的到货量。缺车不结转，下单早于起月则无法补货。关闭报告后输入不保留。</small
      >
      <p v-if="tooLate" class="notice">提前期覆盖了整个试算期，新增订单无法在期内到货。</p>
      <div class="toolbar">
        <button type="submit" class="primary" :disabled="loading || exporting || !!pasted">
          {{ result || changed ? '重新试算' : '计算补货建议' }}
        </button>
        <button type="button" @click="clear">清空试算</button>
        <button
          type="button"
          class="push"
          v-if="plan"
          :disabled="exporting || !!pasted"
          @click="downloadPlan"
        >
          <Download :size="15" />导出试算 Excel
        </button>
      </div>
      <p v-if="pasted" role="status" class="muted">请先应用或放弃粘贴内容，再试算或导出。</p>
      <p v-if="validation" id="inventoryError" class="error" role="alert">{{ validation.message }}</p>
      <p v-else-if="changed" role="status" class="muted">输入或数据版本有变化，请重新试算。</p>
      <Feedback
        :loading="loading || exporting"
        :error="error || exportError"
        :label="exporting ? '正在生成试算表…' : '正在试算…'"
      />
      <template v-if="result">
        <h4 role="status">试算结果 · {{ form.start }} 至 {{ rows.at(-1)?.month }}（辆）</h4>
        <dl class="facts" id="inventoryTotals">
          <div>
            <dt>门店需求合计</dt>
            <dd>{{ fmt(result.total_demand) }}</dd>
          </div>
          <div>
            <dt>仅确定到货时缺车</dt>
            <dd>{{ fmt(result.total_shortage) }}</dd>
          </div>
          <div>
            <dt>建议新增到货</dt>
            <dd>{{ fmt(result.total_additional) }}</dd>
          </div>
          <div>
            <dt>补货后仍缺</dt>
            <dd>{{ fmt(result.total_unmet) }}</dd>
          </div>
        </dl>
        <p class="muted">期初含上月建议补货后的结余，新增到货量以满足当月需求并达到月末目标为准。</p>
        <div class="table-wrap" tabindex="0" role="region" aria-label="逐月补货建议">
          <table>
            <thead>
              <tr>
                <th>月份</th>
                <th>门店需求</th>
                <th>确定到货</th>
                <th>原缺车</th>
                <th>期初</th>
                <th>建议新增到货</th>
                <th>下单月份</th>
                <th>仍缺</th>
                <th>期末</th>
              </tr>
            </thead>
            <tbody id="inventoryRows">
              <tr v-for="row in result.rows" :key="row.month">
                <th scope="row">{{ row.month }}</th>
                <td>
                  {{ fmt(row.demand) }}<small>{{ row.manual ? '手填' : '份额估算' }}</small>
                </td>
                <td>{{ fmt(row.incoming) }}</td>
                <td>{{ fmt(row.shortage) }}</td>
                <td>{{ fmt(row.opening) }}</td>
                <td>
                  <strong>{{ fmt(row.additional) }}</strong>
                </td>
                <td>
                  {{
                    row.order_month ??
                    (row.unmet || row.closing < Number(form.target) ? '来不及' : '无需补货')
                  }}<small v-if="row.order_month && row.order_month < result.current_month"
                    >已过期</small
                  >
                </td>
                <td>{{ fmt(row.unmet) }}</td>
                <td>{{ fmt(row.closing) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
    </form>
  </section>
</template>

<style scoped>
#inventoryPlan {
  border: 1px solid #b8dcd6;
  border-radius: var(--radius-sm);
  padding: 14px;
  background: #f6fbfa;
}
.inputs {
  display: grid;
  gap: 10px;
  grid-template-columns: repeat(auto-fit, minmax(min(125px, 100%), 1fr));
}
.inputs label {
  min-width: 0;
}
#inventoryForm input,
#inventoryForm textarea,
#inventoryForm select {
  width: 100%;
}
.paste summary {
  color: var(--blue);
  padding-block: 3px;
}
.paste textarea {
  resize: vertical;
  tab-size: 10;
}
input[aria-invalid='true'] {
  border-color: var(--danger);
}
.schedule {
  table-layout: fixed;
  white-space: normal;
}
#inventoryForm table {
  background: white;
}
#inventoryForm :is(th, td) {
  padding: 6px 8px;
  vertical-align: middle;
}
#inventoryForm tbody th {
  position: static;
  background: inherit;
  color: var(--ink);
}
#inventoryForm th small,
#inventoryRows small {
  display: block;
  font-weight: 400;
}
@media (max-width: 530px) {
  #inventoryPlan {
    padding: 10px;
  }
  .inputs {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  #inventoryForm :is(th, td) {
    padding: 5px 3px;
  }
  #inventoryForm input,
  #inventoryForm select {
    padding: 6px;
  }
}
</style>
