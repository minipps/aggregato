<script setup lang="ts">
/** The less common actions on something, behind one button. Buttons and links go in the slot. */
import { ref, useId, useTemplateRef } from 'vue'

import AppIcon from '@/components/AppIcon.vue'
import { useOutside } from './outside'

defineProps<{ label: string }>()

const root = useTemplateRef('root')
const opener = useTemplateRef('opener')
const open = ref(false)
const list = useId()

useOutside(root, () => { open.value = false })

/** Focus goes back first, so that a dialog opened by the choice returns it to a place that stays. */
function dismiss(): void {
  if (!open.value) return
  opener.value?.focus()
  open.value = false
}

function choose(event: Event): void {
  if ((event.target as Element).closest('a, button')) dismiss()
}
</script>

<template>
  <div ref="root" class="more" @keydown.esc="dismiss">
    <button ref="opener" type="button" class="more__button" :aria-label="label" :title="label" :aria-expanded="open" :aria-controls="list" @click="open = !open">
      <AppIcon name="more" />
    </button>
    <div v-show="open" :id="list" class="more__list" @click="choose"><slot /></div>
  </div>
</template>

<style scoped>
.more {
  position: relative;
}

.more__button {
  display: grid;
  padding: var(--space-2);
}

.more__button .icon {
  stroke-width: 3;
}

.more__list {
  position: absolute;
  top: calc(100% + var(--space-1));
  right: 0;
  z-index: 1;
  display: grid;
  width: max-content;
  max-width: calc(100vw - 2 * var(--space-6));
  padding: var(--space-1);
  border: 1px solid var(--border-strong);
  border-radius: var(--radius);
  background: var(--surface);
  box-shadow: 0 1rem 2rem color-mix(in srgb, var(--ctp-crust) 60%, transparent);
}

.more__list > :slotted(*) {
  display: grid;
  padding: var(--space-2) var(--space-3);
  border-radius: var(--radius-sm);
  background: none;
  color: var(--text);
  font-size: 0.95rem;
  font-weight: 600;
  text-align: left;
  text-decoration: none;
}

.more__list > :slotted(:hover:not(:disabled)) {
  background: var(--surface-raised);
}
</style>
