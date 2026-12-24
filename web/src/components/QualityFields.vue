<script setup lang="ts">
import { computed } from 'vue'
import { fieldLabels, type DataQuality } from '../api/market'
import { fieldCompleteness, type IssueKind } from '../api/quality'
import { monthLabel } from '../api/terms'
import { dateTime, fmt } from '../api/view'
import { useSession } from '../stores/session'

const props = defineProps<{ quality: DataQuality; scope: string }>()
defineEmits<{ records: [kind: IssueKind] }>()
const session = useSession()
const fields = computed(() => props.quality.field_quality)
const raw = computed(() => props.quality.raw_fields)
const batches = computed(() => props.quality.ingestion.stages)
const published = computed(() => props.quality.provenance.active_version === 'extended')
const addedMonths = computed(() =>
  published.value ? props.quality.version_diff.added_months.length : 0,
)
const addedSpecs = computed(() =>
  published.value ? props.quality.version_diff.approved_incremental_specs : 0,
)
</script>

<template>
  <details class="panel" id="fieldQuality">
    <summary>
      核心字段完整性
      <small>原始数据 {{ fieldCompleteness(raw) }} · 清洗后 {{ fieldCompleteness(fields) }}</small>
    </summary>
    <div class="stack">
      <div class="grid-2">
        <div>
          <h3>原始数据</h3>
          <p v-if="raw">
            {{ fmt(raw.nonempty_cells) }} / {{ fmt(raw.total_cells) }} 格非空，缺失
            {{ fmt(raw.missing_cells) }} 格。
          </p>
          <p v-else>缺少原始记录统计，无法评估清洗前完整率。</p>
        </div>
        <div>
          <h3>清洗后数据</h3>
          <p>
            {{ fmt(fields.nonempty_cells) }} / {{ fmt(fields.total_cells) }} 格非空，缺失
            {{ fmt(fields.missing_cells) }} 格，涉及 {{ fmt(fields.missing_rows) }} 条记录。
          </p>
        </div>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>缺失单元格（格）</th>
              <th v-for="label in fieldLabels" :key="label" class="num">{{ label }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="batch in batches" :key="batch.name">
              <td>{{ batch.name }}</td>
              <td class="num" v-for="(label, k) in fieldLabels" :key="label">
                {{ fmt(batch.missing_by_field[k]) }}
              </td>
            </tr>
            <tr>
              <td>清洗后合计</td>
              <td v-for="(label, k) in fieldLabels" :key="label" class="num">
                {{ fmt(fields.missing_by_field[k]) }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="toolbar">
        <p>
          有
          {{ fmt(fields.placeholder_maker_rows) }}
          条记录使用“未知厂商”占位，计入非空格数，但厂商信息仍待确认。
        </p>
        <button
          v-if="session.analyst && fields.missing_rows"
          class="link push"
          @click="$emit('records', 'missing')"
        >
          核对缺失字段
        </button>
      </div>
      <details v-if="batches.length">
        <summary>清洗前后的样本数量</summary>
        <article v-for="batch in batches" :key="batch.name">
          <h3>{{ batch.name }}</h3>
          <p>
            {{ batch.source }}。清洗前 {{ fmt(batch.input_rows) }} 条，剔除
            {{ fmt(batch.dropped_rows) }} 条，保留 {{ fmt(batch.output_rows) }} 条。厂商占位填充
            {{ fmt(batch.maker_filled_rows) }} 条。
          </p>
          <small
            >缺少或无法识别的月份 {{ fmt(batch.invalid_month_rows) }} 条、销量
            {{ fmt(batch.invalid_sales_rows) }} 条、车系
            {{ fmt(batch.invalid_vehicle_rows) }} 条。</small
          >
        </article>
        <p class="muted">
          同一条记录可缺少多个字段，涉及记录数按行去重。非空值也可能无法识别，完整率仅衡量非空比例。
        </p>
      </details>
    </div>
  </details>
  <details class="panel" id="sourceScope">
    <summary>数据来源与统计口径</summary>
    <dl>
      <div>
        <dt>数据类型</dt>
        <dd>车型月度销量、车辆配置参数</dd>
      </div>
      <div>
        <dt>统计粒度</dt>
        <dd>月度</dd>
      </div>
      <div>
        <dt>分析对象</dt>
        <dd>车系及所属厂商</dd>
      </div>
      <div>
        <dt>车型配置规模</dt>
        <dd>{{ fmt(quality.spec_rows) }} 款</dd>
      </div>
      <div>
        <dt>数据覆盖范围</dt>
        <dd>{{ scope }}</dd>
      </div>
      <div>
        <dt>数据截止月份</dt>
        <dd>{{ monthLabel(quality.sales_end) }}</dd>
      </div>
    </dl>
    <p>
      销量依据{{
        quality.history.applicable ? '基准数据集中的车型月度销量表' : '导入的月度销量表'
      }}，原始统计口径未确认，无法区分零售与批发销量。<template v-if="addedMonths"
        >新增 {{ fmt(addedMonths) }} 个月的销量来自鸥维数据月榜。</template
      >
    </p>
    <p>
      动力类型按月份匹配{{ quality.specs_origin }}。<template v-if="addedSpecs"
        >另纳入汽车之家在售配置 {{ fmt(addedSpecs) }} 款。</template
      >
      销量用于近似观察需求，分析结果仅适用于当前样本。
    </p>
    <p class="muted">
      最近成功更新 {{ quality.last_update_at ? dateTime(quality.last_update_at) : '暂无记录' }} ·
      本次读取 {{ dateTime(quality.read_at) }}（北京时间）
    </p>
  </details>
</template>

<style scoped>
.panel {
  font-size: 13px;
}
.panel > summary {
  font-size: 14px;
}
summary small {
  font-weight: 400;
  margin-left: 10px;
}
h3 {
  font-size: 13px;
  margin-bottom: 4px;
}
p {
  line-height: 1.8;
}
article + article,
article + p,
dl + p,
p + p {
  margin-top: 10px;
}
dl {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(280px, 100%), 1fr));
  gap: 12px;
}
dd {
  font-size: 13px;
  font-weight: 500;
}
#fieldQuality .table-wrap {
  margin: 0;
}
@media (max-width: 520px) {
  summary small {
    display: block;
    margin: 4px 0 0;
  }
}
</style>
