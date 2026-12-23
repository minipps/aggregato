<script setup lang="ts">
/**
 * A dialog over the page, open for as long as it is rendered.
 *
 * The browser keeps the focus inside and gives it back afterwards. Escape and a click beside the
 * dialog ask to close it, unless `busy`.
 */
import { onBeforeUnmount, onMounted, useId, useTemplateRef } from 'vue'

import AppIcon from '@/components/AppIcon.vue'

const props = defineProps<{ title: string; busy?: boolean }>()
const emit = defineEmits<{ close: [] }>()

const dialog = useTemplateRef('dialog')
const heading = useId()

function close(): void {
  if (!props.busy) emit('close')
}

onMounted(() => dialog.value?.showModal())
onBeforeUnmount(() => dialog.value?.close())
</script>

<template>
  <dialog ref="dialog" class="modal" :aria-labelledby="heading" @cancel.prevent="close" @click.self="close">
    <div class="modal__inside">
      <header>
        <h2 :id="heading">{{ title }}</h2>
        <button type="button" class="modal__close" aria-label="Close" :disabled="busy" @click="close"><AppIcon name="close" /></button>
      </header>
      <slot />
    </div>
  </dialog>
</template>

<style scoped>
.modal {
  width: min(36rem, calc(100vw - 2 * var(--space-4)));
  max-height: calc(100dvh - 2 * var(--space-4));
  padding: 0;
  overflow-y: auto;
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-xl);
  background: var(--surface);
  color: var(--text);
}

.modal::backdrop {
  background: color-mix(in srgb, var(--ctp-crust) 70%, transparent);
  backdrop-filter: blur(3px);
}

/* Covers the whole dialog, so that only a click beside it reaches the dialog itself. */
.modal__inside {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: var(--space-4);
  padding: var(--space-6);
}

.modal header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
}

.modal h2 {
  margin: 0;
  font-size: 1.25rem;
}

.modal :deep(p) {
  margin: 0;
}

.modal__close {
  display: grid;
  padding: var(--space-2);
  border-color: transparent;
  background: none;
  color: var(--text-muted);
}
</style>
