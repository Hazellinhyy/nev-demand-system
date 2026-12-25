<script setup lang="ts">
defineOptions({ name: 'LoadFeedback' })
// 加载、失败、空数据三种状态各自独立呈现；失败时说明原因并允许重试。
withDefaults(
  defineProps<{
    error?: string
    loading?: boolean
    empty?: boolean
    label?: string
    emptyText?: string
    onRetry?: () => unknown
  }>(),
  { emptyText: '暂无数据' },
)
</script>

<template>
  <div v-if="error" role="alert" class="error toolbar">
    <span class="wraptext">{{ error }}</span>
    <button type="button" v-if="onRetry" @click="onRetry()">重试</button>
  </div>
  <div v-else-if="loading" role="status" class="placeholder">
    <i class="spinner"></i>{{ label || '正在加载…' }}
  </div>
  <div v-else-if="empty" class="placeholder empty" role="status">{{ emptyText }}</div>
</template>
