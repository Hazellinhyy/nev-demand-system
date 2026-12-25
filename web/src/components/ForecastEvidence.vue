<script setup lang="ts">
import { versionTitle } from '../api/terms'

defineProps<{
  data: {
    version_key: string
    spec_revision: string
    source_digest: string
    base_file_digest?: string
    version_digest: string
    observations: Record<string, string | number | null>[]
  }
}>()
</script>

<template>
  <details class="panel">
    <summary>样本明细与能源依据 · {{ data.observations.length }} 条</summary>
    <p class="note">
      {{ versionTitle(data.version_key) }} · 销量作为需求的近似观测指标。参数版本
      {{ data.spec_revision || '未记录' }}。
    </p>
    <p class="note">
      销量来源校验值 · <code>{{ data.base_file_digest || data.source_digest || '未记录' }}</code>
    </p>
    <p class="note">
      市场版本校验值 · <code>{{ data.version_digest || '未记录' }}</code>
    </p>
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>月份</th>
            <th>排名</th>
            <th>厂商</th>
            <th>销量（辆）</th>
            <th>能源类别</th>
            <th>依据及生效月</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(r, i) in data.observations" :key="i">
            <td>{{ r.月份 }}</td>
            <td>{{ r.排名 ?? '—' }}</td>
            <td>{{ r.厂商 }}</td>
            <td>{{ r.销量 }}</td>
            <td>{{ r.能源类别 }}</td>
            <td class="wrap">{{ r.依据及生效月 }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </details>
</template>
