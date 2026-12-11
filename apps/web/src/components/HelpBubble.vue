<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'






const props = withDefaults(
  defineProps<{

    title: string

    label?: string

    tone?: 'teal' | 'caution'

    align?: 'right' | 'left'

    compact?: boolean
  }>(),
  {
    tone: 'teal',
    align: 'right',
    compact: false,
  }
)

const open = ref(false)
const anchorRef = ref<HTMLElement | null>(null)
const triggerRef = ref<HTMLButtonElement | null>(null)

function toggle() {
  open.value = !open.value
}

function close(restoreFocus = false) {
  if (!open.value) return
  open.value = false
  if (restoreFocus) {
    triggerRef.value?.focus()
  }
}

function handleDocumentPointerDown(event: PointerEvent) {
  if (!open.value) return
  const target = event.target as Node | null
  if (anchorRef.value && target && !anchorRef.value.contains(target)) {
    close(false)
  }
}

function handleDocumentKeydown(event: KeyboardEvent) {
  if (!open.value) return
  if (event.key === 'Escape') {
    event.preventDefault()
    close(true)
  }
}

onMounted(() => {
  document.addEventListener('pointerdown', handleDocumentPointerDown)
  document.addEventListener('keydown', handleDocumentKeydown)
})

onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', handleDocumentPointerDown)
  document.removeEventListener('keydown', handleDocumentKeydown)
})
</script>

<template>
  <div ref="anchorRef" class="help-bubble-anchor">
    <button
      ref="triggerRef"
      type="button"
      :class="[
        'help-trigger',
        props.tone === 'caution' ? 'tone-caution' : '',
        props.compact ? 'compact' : '',
      ]"
      :aria-expanded="open"
      @click="toggle"
    >
      <span class="help-dot" aria-hidden="true">?</span>
      <span>{{ props.label ?? props.title }}</span>
    </button>

    <div
      v-if="open"
      :class="[
        'help-popover',
        props.align === 'left' ? 'align-left' : '',
        props.tone === 'caution' ? 'tone-caution' : '',
      ]"
      role="dialog"
      :aria-label="props.title"
    >
      <div class="help-popover-head">
        <b>{{ props.title }}</b>
        <button type="button" class="help-close" aria-label="关闭说明" @click="close(true)">×</button>
      </div>
      <div class="help-popover-body">
        <slot />
      </div>
    </div>
  </div>
</template>
