<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowUpRight, ChevronRight, Clock3, RefreshCw } from '@lucide/vue'
import { chargingTrend, sourceLink, useFreshness } from '../api/freshness'
import { monthLabel } from '../api/terms'
import { fmt } from '../api/view'
import LineChart from './LineChart.vue'
import Modal from './Modal.vue'

const { data, loading, error, refresh } = useFreshness()
const open = ref(false)
const status = {
  idle: '暂无检查记录',
  checking: '正在检查',
  pending: '暂未发现新月报',
  unpublished: '尚未发布',
  updated: '已更新',
  current: '没有新数据',
  error: '检查失败',
}
const mode = { auto: '自动选择来源', online: '在线检查', offline: '离线检查' }
const clock = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Asia/Shanghai',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
})
function stamp(value: string | null) {
  if (!value || !Number.isFinite(Date.parse(value))) return '暂无记录'
  return clock.format(new Date(value))
}
const lastCheck = computed(() => {
  const dates = [data.value?.sales.checked_at, data.value?.charging.checked_at]
  return dates
    .filter((date): date is string => !!date && Number.isFinite(Date.parse(date)))
    .sort((a, b) => Date.parse(b) - Date.parse(a))[0]
})
const rows = computed(() =>
  (data.value?.charging.items ?? [])
    .map((row) => ({ ...row, source: sourceLink(row.url) }))
    .sort((a, b) => b.month.localeCompare(a.month)),
)
const latest = computed(() => rows.value[0])
const trend = computed(() => chargingTrend([...rows.value].reverse()))
const schedule = computed(() => (data.value?.enabled ? '自动更新' : '自动更新已关闭'))
const checkLabel = computed(() => {
  if (error.value) return '状态暂不可用'
  if (data.value?.sales.status === 'checking' || data.value?.charging.status === 'checking')
    return '正在检查'
  if (data.value?.sales.status === 'error' || data.value?.charging.status === 'error') return '检查异常'
  return schedule.value
})
</script>

<template>
  <button
    v-if="data"
    type="button"
    id="dataFreshness"
    class="freshness"
    aria-haspopup="dialog"
    :aria-expanded="open"
    @click="open = true"
  >
    <span class="state">
      <RefreshCw v-if="data.enabled" :size="14" aria-hidden="true" />
      <Clock3 v-else :size="14" aria-hidden="true" />{{ checkLabel }}
    </span>
    <span class="checked">{{ lastCheck ? '最近检查 ' + stamp(lastCheck) : '暂无检查记录' }}</span>
    <span class="sales"
      >车型销量 <b>{{ data.sales.month || '暂无' }}</b></span
    >
    <span
      >充电设施 <b>{{ latest?.month || '暂无' }}</b></span
    >
    <span class="more">时效详情<ChevronRight :size="15" aria-hidden="true" /></span>
  </button>
  <Modal v-if="data && open" id="freshnessDialog" title="数据时效" @close="open = false">
    <p v-if="error" class="note" role="status">
      暂时无法获取更新状态，以下为上次读取的记录。
      <button type="button" class="link" :disabled="loading" @click="refresh">重试</button>
    </p>
    <div class="schedule">
      <b>{{ schedule }}</b>
      <span v-if="data.enabled">每 {{ data.hours }} 小时检查一次</span>
      <span>{{ mode[data.mode] }}</span>
      <span v-if="data.enabled && data.next_check">下次检查 {{ stamp(data.next_check) }}</span>
    </div>
    <p class="note">检查时间采用北京时间。即使最近完成了检查，数据源也可能还未发布新月份。</p>
    <section>
      <h3>
        月度销量 <strong>{{ monthLabel(data.sales.month) }}</strong>
      </h3>
      <p class="check">
        <template v-if="data.sales.checked_at">最近检查 {{ stamp(data.sales.checked_at) }}</template>
        <span>
          <template v-if="data.sales.target">{{ monthLabel(data.sales.target) }}</template>
          {{ status[data.sales.status] }}
        </span>
      </p>
      <p class="note">这里显示全站最新入库月。首页图表按所选时间和筛选条件统计。空榜不计为零销量。</p>
    </section>
    <section>
      <h3>
        全国充电设施 <strong v-if="latest">{{ monthLabel(latest.month) }}</strong>
      </h3>
      <p class="check">
        <template v-if="data.charging.checked_at"
          >最近检查 {{ stamp(data.charging.checked_at) }}</template
        >
        <span>{{ status[data.charging.status] }}</span>
      </p>
      <p class="note">国家能源局公布的月末存量反映补能环境，不能据此推断车型销量或购车意愿。</p>
      <template v-if="latest">
        <p class="totals">
          <span
            >全国 <b>{{ fmt(latest.total) }}</b> 万枪</span
          >
          <span>公共 {{ fmt(latest.public) }} 万枪</span>
          <span>私人 {{ fmt(latest.private) }} 万枪</span>
        </p>
        <LineChart v-if="rows.length > 1" id="chargingTrend" v-bind="trend" unit="万枪" />
        <p class="note" v-if="trend.labels.length > rows.length">图中断点表示该月没有收录数据。</p>
        <p class="note">单位为万枪。各项单独四舍五入，分项之和与全国存量可能略有差异。</p>
        <div class="table-wrap">
          <table id="chargingHistory" aria-label="国家能源局各月充电设施存量，单位为万枪">
            <thead>
              <tr>
                <th scope="col">月份与原文</th>
                <th scope="col" class="num">全国</th>
                <th scope="col" class="num">公共</th>
                <th scope="col" class="num">私人</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in rows" :key="row.month">
                <td>
                  <a
                    v-if="row.source"
                    :href="row.source"
                    :aria-label="row.month + ' 国家能源局原文，在新标签页打开'"
                    target="_blank"
                    rel="noopener noreferrer"
                    >{{ row.month }} <ArrowUpRight :size="13" aria-hidden="true"
                  /></a>
                  <template v-else>{{ row.month }}</template>
                  <small>{{ stamp(row.published).slice(0, 10) }} 发布</small>
                </td>
                <td class="num">{{ fmt(row.total) }}</td>
                <td class="num">{{ fmt(row.public) }}</td>
                <td class="num">{{ fmt(row.private) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
      <p v-else class="note">暂未收录充电设施月报。</p>
    </section>
  </Modal>
</template>

<style scoped>
.freshness {
  width: 100%;
  padding: 8px 14px;
  background: #eef3fe;
  border: 1px solid #dfe7f8;
  border-radius: 11px;
  justify-content: start;
  gap: clamp(12px, 2vw, 28px);
  color: #475a79;
  font-size: 12px;
  font-weight: 450;
}
.freshness span,
#chargingHistory a {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.state,
.more {
  color: var(--blue);
  font-weight: 600;
}
.sales {
  margin-left: auto;
}
.freshness b {
  color: var(--ink);
  font-weight: 600;
}
#freshnessDialog {
  width: min(700px, 94vw);
  overflow-y: auto;
  overscroll-behavior: contain;
}
#freshnessDialog :deep(.modal-inner > header) {
  position: sticky;
  top: 0;
  z-index: 2;
  padding-block: 10px;
  margin-block: -10px 6px;
  background: white;
}
.schedule,
.check,
.totals {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 16px;
  font-size: 13px;
}
.schedule b,
.check span,
h3 strong,
.totals b {
  color: var(--blue);
  font-weight: 620;
}
.check {
  margin-block: 4px;
}
section {
  border-top: 1px solid var(--line);
  margin-top: 15px;
  padding-top: 15px;
}
h3 strong {
  margin-left: 6px;
}
.totals {
  margin-top: 10px;
}
.totals b {
  font-size: 19px;
}
.table-wrap {
  max-height: none;
  margin-top: 12px;
}
#chargingHistory :is(th, td) {
  padding: 7px 11px;
}
#chargingHistory small {
  display: block;
}
@container (max-width: 710px) {
  .freshness {
    display: grid;
    grid-template-columns: auto 1fr auto;
    justify-items: start;
    gap: 5px 14px;
    padding: 9px 12px;
  }
  .sales {
    margin-left: 0;
  }
  .more {
    grid-column: 3;
    grid-row: 1 / 3;
  }
}
@container (max-width: 410px) {
  .freshness {
    grid-template-columns: auto 1fr;
    gap: 4px 10px;
  }
  .checked {
    grid-column: 1 / -1;
    grid-row: 3;
  }
  .more {
    grid-column: 2;
    grid-row: 1;
    justify-self: end;
  }
}
@media (max-width: 460px) {
  #chargingHistory :is(th, td) {
    padding: 7px 4px;
    font-size: 12px;
  }
}
</style>
