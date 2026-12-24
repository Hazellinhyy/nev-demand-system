<script setup lang="ts">
defineOptions({ name: 'LoadFeedback' })
defineProps<{
  error?: string
  loading?: boolean
  empty?: boolean
  label?: string
  onRetry?: () => unknown
}>()
</script>

<template>
  <div v-if="error" role="alert" class="error toolbar">
    {{ error }} <button v-if="onRetry" @click="onRetry()">重试</button>
  </div>
  <div v-else-if="loading" role="status" class="placeholder">
    <i class="spinner"></i>{{ label || '正在加载…' }}
  </div>
  <div v-else-if="empty" class="placeholder">暂无符合条件的记录</div>
</template>
