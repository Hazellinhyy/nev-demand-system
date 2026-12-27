<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { RefreshCw, ArrowUpRight, Download } from '@lucide/vue'
import { download } from '../api'
import type { DataQuality } from '../api/market'
import { monthLabel, versionTitle, taskTitle } from '../api/terms'
import { dateTime, fmt, pct, useAction, useLoad } from '../api/view'
import Feedback from '../components/Feedback.vue'

interface Edition {
  version_key: string
  start: string | null
  end: string | null
  sales_rows: number
  spec_rows: number
  published_at: string | null
  accepted_at: string | null
  source: string
  version_digest: string
  spec_revision: string
  base_file_digest: string
  specs_file_digest: string
  spec_digest: string | null
  published_snapshots: Record<string, string>
}
interface Batch {
  key: string
  executed_at: string | null
  evidence_at: string | null
  scope: string
  issue: string
  checked: number | null
  corrected: number | null
  unit: string
  basis: string
  result: string
  source: string
}
interface Management {
  versions: Edition[]
  version_diff: DataQuality['version_diff']
  live_validation: DataQuality['live_validation']
  last_task: { kind: string; state: string; finished: string | null } | null
  governance: Batch[]
}
const governance = useRoute().path === '/governance'
const { data, loading, error, load } = useLoad<Management>()
const { problem, busy, perform } = useAction()
const diff = computed(() => data.value?.version_diff)
const live = computed(() => data.value?.live_validation)
const batches: Record<string, string> = {
  may: 'compare.csv?mode=release',
  groups: 'historical-groups.csv',
  high: 'high-sales.csv',
  audited: 'audited-sales.csv',
}
const refresh = () => load('/api/admin/data-versions')
function exportBatch(batch: Batch) {
  return perform((signal) =>
    download('/api/update-center/' + batches[batch.key], batch.issue + '.csv', signal),
  )
}
void refresh()
</script>

<template>
  <div class="stack">
    <header class="section-head">
      <p class="muted">
        {{
          governance
            ? '各批次按原核验范围单独统计，范围可能重叠。'
            : '对照两个已发布数据集，查看销量变化与配置核验情况。'
        }}
      </p>
      <button @click="refresh" :disabled="loading"><RefreshCw :size="15" />重新读取</button>
    </header>
    <Feedback :loading="loading" :error="error" :on-retry="refresh" />
    <template v-if="data && diff && live">
      <template v-if="!governance">
        <section class="panel stack" id="versionTable">
          <header class="section-head">
            <h2>已发布数据集</h2>
            <RouterLink to="/updates">数据采集任务 <ArrowUpRight :size="14" /></RouterLink>
          </header>
          <div v-for="v in data.versions" :key="v.version_key" class="edition">
            <div class="edition-row">
              <div>
                <b>{{ versionTitle(v.version_key) }}</b><small>{{
                  v.start && v.end ? monthLabel(v.start) + ' — ' + monthLabel(v.end) : '暂无数据'
                }}</small>
              </div>
              <div>
                <small>销量记录</small><strong>{{ fmt(v.sales_rows) }} 条</strong>
              </div>
              <div>
                <small>车型配置</small><strong>{{ fmt(v.spec_rows) }} 款</strong>
              </div>
              <div>
                <small>发布时间</small>{{ v.published_at ? dateTime(v.published_at) : '未记录' }}
              </div>
            </div>
            <p class="source">
              {{ v.source
              }}<template v-if="v.accepted_at"> · 销量入库时间 {{ dateTime(v.accepted_at) }}</template>
            </p>
            <details class="version-proof">
              <summary>版本详情与校验依据</summary>
              <dl>
                <div>
                  <dt>数据版本摘要</dt>
                  <dd>
                    <code>{{ v.version_digest }}</code>
                  </dd>
                </div>
                <div>
                  <dt>销量来源摘要</dt>
                  <dd>
                    <code>{{ v.base_file_digest }}</code>
                  </dd>
                </div>
                <div>
                  <dt>配置来源摘要</dt>
                  <dd>
                    <code>{{ v.specs_file_digest }}</code>
                  </dd>
                </div>
                <div>
                  <dt>配置版本</dt>
                  <dd>{{ v.spec_revision === 'baseline' ? '基准配置' : v.spec_revision }}</dd>
                </div>
                <div v-if="v.spec_digest">
                  <dt>新增配置摘要</dt>
                  <dd>
                    <code>{{ v.spec_digest }}</code>
                  </dd>
                </div>
                <div v-for="(digest, month) in v.published_snapshots" :key="month">
                  <dt>{{ month }} 销量快照</dt>
                  <dd>
                    <code>{{ digest }}</code>
                  </dd>
                </div>
              </dl>
            </details>
          </div>
          <p class="muted" v-if="data.last_task">
            最近任务 · {{ taskTitle(data.last_task.kind) }} · {{ data.last_task.state }}
            <template v-if="data.last_task.finished">
              · 结束于 {{ dateTime(data.last_task.finished) }}</template
            >
          </p>
          <p v-else class="muted">尚无更新任务记录</p>
        </section>
        <section class="panel stack" id="versionDifference">
          <header class="section-head">
            <h2>版本变化</h2>
            <small>基准数据集 → 最新发布版本</small>
          </header>
          <dl class="facts">
            <div>
              <dt>新增销量记录</dt>
              <dd>{{ fmt(diff.added_rows) }} 条</dd>
            </div>
            <div>
              <dt>移除销量记录</dt>
              <dd>{{ fmt(diff.deleted_rows) }} 条</dd>
            </div>
            <div>
              <dt>内容修订</dt>
              <dd>{{ fmt(diff.revised_rows) }} 条</dd>
            </div>
            <div>
              <dt>仅排名变化</dt>
              <dd>{{ fmt(diff.rank_changed_rows) }} 条</dd>
            </div>
            <div>
              <dt>新增车型配置</dt>
              <dd>{{ fmt(diff.approved_incremental_specs) }} 款</dd>
            </div>
          </dl>
          <p class="muted">新增月份 · {{ diff.added_months.map(monthLabel).join('、') || '无' }}</p>
          <p
            v-if="diff.baseline_rows + diff.added_rows - diff.deleted_rows !== diff.extended_rows"
            class="error"
          >
            两版销量记录总数与增减量不一致，请核对来源。
          </p>
        </section>
        <section class="panel stack" id="liveValidation">
          <header class="section-head">
            <h2>当前配置核验与隔离</h2>
            <RouterLink to="/governance">数据治理 <ArrowUpRight :size="14" /></RouterLink>
          </header>
          <dl class="facts">
            <div>
              <dt>有效配置</dt>
              <dd>{{ fmt(live.active_spec_count) }} 款</dd>
            </div>
            <div>
              <dt>问题配置</dt>
              <dd>{{ fmt(live.issue_spec_count) }} 款</dd>
            </div>
            <div>
              <dt>有效配置占比</dt>
              <dd>{{ live.pass_rate == null ? '未评估' : pct(live.pass_rate) }}</dd>
              <dd class="muted">
                {{ fmt(live.active_spec_count) }} / {{ fmt(live.evaluated_spec_count) }} 款
              </dd>
            </div>
            <div>
              <dt>隔离销量快照</dt>
              <dd>{{ fmt(live.isolated_sales_snapshots) }} 份</dd>
            </div>
            <div>
              <dt>隔离配置页</dt>
              <dd>{{ fmt(live.isolated_spec_pages) }} 页</dd>
            </div>
          </dl>
          <p class="muted">{{ live.scope }}</p>
        </section>
      </template>
      <template v-else>
        <section class="panel stack" id="historyScope">
          <header class="section-head">
            <h2>核验批次</h2>
            <RouterLink to="/history">历史数据核验 <ArrowUpRight :size="14" /></RouterLink>
          </header>
          <p class="muted">{{ diff.historical_scope }}</p>
          <Feedback :empty="!data.governance.length" />
          <p v-if="problem" class="error">{{ problem }}</p>
          <article v-for="batch in data.governance" :key="batch.key" class="batch">
            <div class="batch-main">
              <div>
                <b>{{ batch.issue }}</b><small>{{ batch.scope }}</small>
              </div>
              <div>
                <small>核验数量</small
                ><strong>{{
                  batch.checked == null ? '未记录' : fmt(batch.checked) + ' ' + batch.unit
                }}</strong>
              </div>
              <div>
                <small>实际修正</small
                ><strong>{{
                  batch.corrected == null ? '未记录' : fmt(batch.corrected) + ' ' + batch.unit
                }}</strong>
              </div>
              <button
                v-if="batches[batch.key] && batch.checked != null && batch.corrected != null"
                :disabled="busy"
                @click="exportBatch(batch)"
              >
                <Download :size="14" />{{ batch.key === 'audited' ? '下载全部核验明细' : '下载明细' }}
              </button>
            </div>
            <p class="result">{{ batch.result }}</p>
            <details>
              <summary>核验依据与来源</summary>
              <dl class="facts">
                <div>
                  <dt>执行时间</dt>
                  <dd>{{ batch.executed_at ? dateTime(batch.executed_at) : '未记录' }}</dd>
                </div>
                <div v-if="batch.evidence_at">
                  <dt>取证截止</dt>
                  <dd>{{ dateTime(batch.evidence_at) }}</dd>
                </div>
                <div>
                  <dt>操作来源</dt>
                  <dd>{{ batch.source }}</dd>
                </div>
                <div>
                  <dt>处理依据</dt>
                  <dd>{{ batch.basis }}</dd>
                </div>
              </dl>
            </details>
          </article>
        </section>
      </template>
    </template>
  </div>
</template>

<style scoped>
.edition,
.batch {
  border-top: 1px solid var(--line);
  padding: 18px 0 2px;
}
.edition-row,
.batch-main {
  display: grid;
  grid-template-columns: minmax(190px, 1.65fr) 1fr 1fr 1.35fr;
  align-items: center;
  gap: 12px;
}
.edition-row small,
.batch-main small {
  display: block;
  line-height: 1.9;
}
.batch-main b,
.edition-row b {
  font-size: 16px;
}
.batch-main strong,
.edition-row strong {
  font-size: 18px;
  font-weight: 580;
}
.batch-main button {
  justify-self: end;
}
details {
  font-size: 13px;
  margin-top: 9px;
}
.source,
.result {
  font-size: 13px;
  color: var(--muted);
  margin: 12px 0 0;
}
.version-proof dl {
  padding: 10px 14px;
  background: #f6f9fa;
  border-radius: 8px;
}
.version-proof dl div {
  display: grid;
  grid-template-columns: 160px 1fr;
  gap: 12px;
  padding: 6px 0;
}
.version-proof code {
  overflow-wrap: anywhere;
  font-size: 12px;
}
@media (max-width: 800px) {
  .edition-row,
  .batch-main {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .edition-row div:first-child,
  .batch-main div:first-child,
  .edition-row div:last-child,
  .batch-main button {
    grid-column: span 2;
  }
  .batch-main button {
    justify-self: start;
  }
  .version-proof dl div {
    display: block;
  }
}
</style>
