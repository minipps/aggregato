<script setup lang="ts">
/** Choose the credits that belong to somebody else of the same name. */
import { ref } from 'vue'

import { providerName } from '@/api/providerNames'
import type { Credit, Problem } from '@/api/types'
import ErrorState from '@/components/ErrorState.vue'
import ModalDialog from '@/components/ModalDialog.vue'
import { counted, sentence } from '@/labels'

const props = defineProps<{
  creator: string
  credits: Credit[]
  pending: boolean
  problem: Problem | undefined
}>()
const emit = defineEmits<{ split: [creditIds: number[], newName?: string]; close: [] }>()

const selected = ref<number[]>([])
const name = ref('')

function submit(): void {
  if (selected.value.length && !props.pending) emit('split', selected.value, name.value.trim() || undefined)
}
</script>

<template>
  <ModalDialog :title="`Split “${creator}”`" :busy="pending" @close="emit('close')">
    <p class="muted">Choose the works that are by somebody else of the same name. You can undo this later.</p>
    <form class="split" @submit.prevent="submit">
      <fieldset :disabled="pending">
        <legend class="visually-hidden">Credits of the other creator</legend>
        <label v-for="credit in credits" :key="credit.id" class="split__credit">
          <input v-model="selected" type="checkbox" :value="credit.id" />
          <span>
            <strong>{{ credit.work_title }}</strong>
            <span class="muted">{{ sentence(credit.role) }} · from {{ providerName(credit.source) }}</span>
          </span>
        </label>
      </fieldset>
      <div class="field">
        <label for="split-name">Name of the other creator</label>
        <input id="split-name" v-model="name" :placeholder="creator" :disabled="pending" />
      </div>
      <ErrorState v-if="problem" :problem="problem" />
      <p class="actions">
        <button type="submit" :disabled="!selected.length || pending">
          {{ pending ? 'Splitting…' : selected.length ? `Split off ${counted(selected.length, 'credit')}` : 'Split off' }}
        </button>
        <button type="button" :disabled="pending" @click="emit('close')">Cancel</button>
      </p>
    </form>
  </ModalDialog>
</template>

<style scoped>
.split {
  display: grid;
  gap: var(--space-4);
}

fieldset {
  gap: 0;
  justify-items: stretch;
  min-width: 0;
}

.split__credit {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  padding: var(--space-2) 0;
  cursor: pointer;
}

.split__credit + .split__credit {
  border-top: 1px solid var(--border);
}

.split__credit > span {
  display: grid;
  min-width: 0;
  overflow-wrap: anywhere;
}
</style>
