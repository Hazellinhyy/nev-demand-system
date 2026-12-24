<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount, useId } from 'vue'
import { X } from '@lucide/vue'

defineOptions({ name: 'AppModal' })

defineProps<{ title: string; compact?: boolean }>()
const close = defineEmits<{ close: [] }>()
const dialog = ref<HTMLDialogElement>()
const label = useId()
onMounted(() => dialog.value?.showModal())
onBeforeUnmount(() => dialog.value?.close())
</script>

<template>
  <dialog
    ref="dialog"
    :class="{ compact }"
    :aria-labelledby="label"
    @cancel.prevent="close('close')"
    @click.self="close('close')"
  >
    <div class="modal-inner">
      <header class="section-head">
        <h2 :id="label">{{ title }}</h2>
        <button class="icon" type="button" aria-label="关闭" @click="close('close')">
          <X :size="18" />
        </button>
      </header>
      <slot />
    </div>
  </dialog>
</template>
