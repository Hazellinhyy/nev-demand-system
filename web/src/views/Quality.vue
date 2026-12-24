<script setup lang="ts">
import { computed } from 'vue'
import { fmt, pct, useLoad } from '../api/view'
import type { DataQuality } from '../api/market'
import Feedback from '../components/Feedback.vue'

defineOptions({ name: 'QualityView' })

const { data: q, error, loading, load } = useLoad<DataQuality>()
const diff = computed(() => q.value?.version_diff)
const source = computed(() => q.value?.provenance)
const refresh = () => load('/api/data-quality')
void refresh()
</script>

<template>
  <div class="stack">
    <Feedback :error="error" :loading="loading" :on-retry="refresh" />
    <template v-if="q">
      <div class="kpis" id="qualityGrid">
        <div class="kpi">
          <small>销量记录</small><b>{{ fmt(q.sales_rows) }}</b
          ><span>{{ q.sales_start || '—' }} 至 {{ q.sales_end || '—' }} · {{ q.sales_months }} 月</span>
        </div>
        <div class="kpi">
          <small>配置记录</small><b>{{ fmt(q.spec_rows) }}</b
          ><span>读入 {{ q.spec_columns_loaded }} 个参数列</span>
        </div>
        <div class="kpi">
          <small>核心字段完整率</small><b>{{ pct(q.completeness_rate) }}</b
          ><span>缺失 {{ fmt(q.missing_cells) }} 格</span>
        </div>
        <div class="kpi">
          <small>能源匹配率</small><b>{{ pct(q.energy_match_rate) }}</b
          ><span>已匹配 {{ fmt(q.energy_matched_rows) }} 行</span>
        </div>
      </div>
      <section class="panel stack">
        <h2>样本覆盖与异常</h2>
        <dl class="facts">
          <div>
            <dt>独立车系与厂商</dt>
            <dd>{{ fmt(q.sales_vehicles) }} 个车系 · {{ fmt(q.sales_makers) }} 家厂商</dd>
          </div>
          <div>
            <dt>能源待查</dt>
            <dd>
              未匹配 {{ fmt(q.energy_unmatched_rows) }} · 油电并存 {{ fmt(q.pending_verify_rows) }} ·
              未知 {{ fmt(q.energy_unknown_rows) }}
            </dd>
          </div>
          <div>
            <dt>同月多排名</dt>
            <dd>{{ fmt(q.multi_rank_groups) }} 组</dd>
          </div>
          <div>
            <dt>配置身份冲突与缺项</dt>
            <dd>
              {{ fmt(q.identity_conflict_count) }} 款 · 隔离 {{ fmt(q.isolated_snapshot_count) }} 份
            </dd>
          </div>
          <div>
            <dt>在售参数校验通过率</dt>
            <dd>
              {{ q.spec_validation_pass_rate == null ? '未评估' : pct(q.spec_validation_pass_rate) }}
            </dd>
          </div>
        </dl>
        <ul v-if="q.warnings?.length">
          <li v-for="w in q.warnings" :key="w">{{ w }}</li>
        </ul>
      </section>
      <section v-if="diff" class="panel">
        <h2>版本对比</h2>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>版本</th>
                <th>截止月</th>
                <th>销量行数</th>
                <th>新增 / 删除</th>
                <th>新增月份</th>
                <th>变更情况</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>清洗主表</td>
                <td>{{ diff.baseline_cutoff || '—' }}</td>
                <td>{{ fmt(diff.baseline_rows) }}</td>
                <td>基准</td>
                <td>—</td>
                <td class="wrap">实时对比基准</td>
              </tr>
              <tr>
                <td>自动更新版</td>
                <td>{{ diff.extended_cutoff || '—' }}</td>
                <td>{{ fmt(diff.extended_rows) }}</td>
                <td>{{ fmt(diff.added_rows) }} / {{ fmt(diff.deleted_rows) }}</td>
                <td class="wrap">{{ diff.added_months?.join('、') || '—' }}</td>
                <td class="wrap">
                  内容修订 {{ fmt(diff.revised_rows) }} 行，仅排名变化
                  {{ fmt(diff.rank_changed_rows) }} 行，参数增量
                  {{ fmt(diff.approved_incremental_specs) }} 款，隔离
                  {{ fmt(diff.isolated_incremental_specs) }} 款
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
      <section class="panel" v-if="diff">
        <h2>固定历史核验</h2>
        <p class="muted">{{ diff.historical_scope }}</p>
        <dl class="facts">
          <div>
            <dt>2026 年 5 月修订</dt>
            <dd>
              {{ fmt(diff.may_2026_reconciled_rows) }} 行 · {{ fmt(diff.may_2026_reconciled_cells) }} 格
            </dd>
          </div>
          <div>
            <dt>历史分组核验</dt>
            <dd>{{ fmt(diff.history_53_groups_reconciled) }} 组</dd>
          </div>
          <div>
            <dt>高值核验</dt>
            <dd>{{ fmt(diff.high_45_outliers_reconciled) }} 条</dd>
          </div>
        </dl>
      </section>
      <section class="panel stack" v-if="source">
        <h2>来源与摘要</h2>
        <p>
          {{ source.active_version }} · 截至 {{ source.cutoff_month || '—' }} · 参数版本
          {{ source.spec_revision || 'baseline' }}
        </p>
        <div>
          完整版本摘要<br /><code>{{ source.version_digest || '—' }}</code>
        </div>
        <div>
          {{ source.sales_source_file }}<br /><code>{{ source.sales_source_sha256 }}</code>
        </div>
        <div>
          {{ source.specs_source_file }}<br /><code>{{ source.specs_source_sha256 }}</code>
        </div>
      </section>
      <section v-if="q.metric_definitions?.length" class="panel">
        <h2>指标口径</h2>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>指标</th>
                <th>字段来源</th>
                <th>计算方法</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="m in q.metric_definitions" :key="m.metric">
                <td>{{ m.metric }}</td>
                <td class="wrap">
                  <code>{{ m.field_source }}</code>
                </td>
                <td class="wrap">{{ m.formula }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>
  </div>
</template>
