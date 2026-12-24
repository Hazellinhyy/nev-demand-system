<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { fmt, pct } from '../api/view'

import type { Month } from '../api/research'
const props = defineProps<{ months: Month[] }>()
const selected = ref('')
watch(
  () => props.months,
  (rows) => {
    selected.value = rows.at(-1)?.month || ''
  },
  { immediate: true },
)
const record = computed(() => props.months.find((r) => r.month === selected.value))
const titles: Record<string, string> = {
  battery: '全国装车',
  industry: '全行业产销',
  wholesale: '乘用车批发',
  structure: '乘用车动力结构',
  industry_structure: '全行业动力结构（插混含增程）',
  capacity: '样本容量',
}
const fields: Record<string, string> = {
  total: '装车总量',
  lfp: '磷酸铁锂',
  ncm: '三元电池',
  nev: '新能源销量',
  auto: '全部销量',
  share: '新能源渗透率',
  bev: '纯电',
  phev: '插混',
  erev: '增程',
  bev_kwh: '纯电容量',
  phev_kwh: '插混容量',
  erev_kwh: '增程容量',
  valid: '有效样本',
  sample: '样本数',
  coverage: '覆盖率',
}
function issueLabel(issue: string) {
  const [key, ...values] = issue.split(' ')
  const [domain, field] = key.split('.')
  if (!titles[domain]) return '该月数据有差异，请核对来源。'
  return [titles[domain], fields[field], ...values].filter(Boolean).join(' ')
}
const safe = (url: string) => /^https?:\/\/[^/\s]+/i.test(url)
const columns = ['bev', 'phev', 'erev']
</script>

<template>
  <section class="panel stack">
    <div class="section-head">
      <h2>逐月核验</h2>
      <label
        >查看凭据<select v-model="selected">
          <option v-for="r in months" :key="r.month">{{ r.month }}</option>
        </select></label
      >
    </div>
    <p class="muted">
      全国装车以 GWh 计，销量以万辆计，单车容量以 kWh
      计。乘用车按纯电、狭义插混、增程排列。分项因四舍五入可能有差异。
    </p>
    <div class="table-wrap months">
      <table>
        <thead>
          <tr>
            <th>月份</th>
            <th>全国装车</th>
            <th>磷酸铁锂</th>
            <th>三元</th>
            <th>总量减两项</th>
            <th>全行业新能源 / 总销量</th>
            <th>批发新能源 / 总销量</th>
            <th>三类批发量</th>
            <th>三类容量</th>
            <th>样本覆盖</th>
            <th>装车凭据</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="r in [...months].reverse()"
            :key="r.month"
            :class="{ current: r.month === selected }"
          >
            <td>
              <button class="link" @click="selected = r.month">{{ r.month }}</button>
            </td>
            <td>{{ fmt(r.battery.total) }}</td>
            <td>{{ fmt(r.battery.lfp) }}</td>
            <td>{{ fmt(r.battery.ncm) }}</td>
            <td>{{ fmt(r.battery.residual) }}</td>
            <td>{{ fmt(r.industry.nev) }} / {{ fmt(r.industry.auto) }}</td>
            <td>{{ fmt(r.wholesale.nev) }} / {{ fmt(r.wholesale.auto) }}</td>
            <td>{{ columns.map((k) => fmt(r.structure[k])).join(' / ') }}</td>
            <td>{{ columns.map((k) => fmt(r.capacity[k + '_kwh'])).join(' / ') }}</td>
            <td>{{ pct(r.capacity.coverage) }}</td>
            <td>{{ r.issues.length ? '待核对' : r.verified ? '有链接' : '缺证' }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <template v-if="record">
      <h3>{{ selected }} · 原始记录与补充资料</h3>
      <p v-if="record.battery.total != null" class="muted">
        装车量{{ record.assumed_date ? '按次月末推定可用' : '发布' }}日期 {{ record.available }}
      </p>
      <div v-if="record.issues.length" class="notice">
        {{ record.issues.map(issueLabel).join('。') }}
      </div>
      <p class="muted">
        全行业新能源渗透率复算 {{ pct(record.industry.calculated_share) }}，乘用车批发复算
        {{ pct(record.wholesale.calculated_share) }}。容量有效样本 {{ fmt(record.capacity.valid) }} /
        {{ fmt(record.capacity.sample) }} 辆。空项保留为缺失。
      </p>
      <div v-for="(entries, k) in record.sources" :key="k" class="sources">
        <b>{{ titles[k] || '其他资料' }}</b>
        <div>
          <div v-for="(e, i) in entries" :key="i">
            {{ e.sheet ? '研究样本第 ' + e.row + ' 行' : '外部月报' }} ·
            {{ e.published || '发布时间待核' }}
            <template v-for="(url, j) in e.urls" :key="j"
              ><a v-if="safe(url)" :href="url" target="_blank" rel="noopener noreferrer"
                >来源 {{ Number(j) + 1 }} ↗</a
              ></template
            >
            <p v-if="e.scope || e.status" class="muted">
              {{ k === 'capacity' && e.sheet ? '按车型销量加权的电池容量' : e.scope }} {{ e.status }}
            </p>
          </div>
        </div>
      </div>
    </template>
  </section>
</template>

<style scoped>
.months {
  max-height: 340px;
}
.current td {
  background: #eff6ff;
}
.sources {
  display: grid;
  grid-template-columns: minmax(90px, 16%) 1fr;
  gap: 10px;
  overflow-wrap: anywhere;
}
.sources a {
  margin-left: 12px;
  white-space: nowrap;
}
</style>
