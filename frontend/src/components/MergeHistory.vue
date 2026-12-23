<script setup lang="ts">
/** Past merges, splits, and resolution decisions, each with its undo. */
import { ref } from 'vue'

import { mergeLog, toProblem, undoMerge } from '@/api/client'
import { readonlyAccess } from '@/api/session'
import type { MergeLogEntry, Problem } from '@/api/types'
import { usePaged } from '@/api/useApi'
import ErrorState from '@/components/ErrorState.vue'
import LoadingState from '@/components/LoadingState.vue'
import LoggedAt from '@/components/LoggedAt.vue'

const emit = defineEmits<{ undone: [] }>()

const log = usePaged(() => mergeLog())
const busy = ref(false)
const failure = ref<{ id: number; problem: Problem } | undefined>()

/** Reload from the newest operation, for a parent that has just made one. */
defineExpose({ reload: log.restart })

function summary(entry: MergeLogEntry): string {
  const others = entry.other_names.map((name) => `“${name}”`).join(', ') || `an unnamed ${entry.subject}`
  const winner = entry.winner_name ? `“${entry.winner_name}”` : undefined
  if (entry.loser_ids.length && entry.operation === 'merge') return `Merged ${others} into ${winner ?? 'another'}`
  if (entry.loser_ids.length) return `Split ${winner ?? 'credits'} off ${others}`
  const both = [winner, others].filter(Boolean).join(' and ')
  if (entry.decision === 'linked') return `Confirmed ${both} are the same`
  return entry.decision ? `Kept ${both} apart` : `Decided about ${both}`
}

async function undo(entry: MergeLogEntry): Promise<void> {
  if (busy.value || readonlyAccess.value !== false) return
  busy.value = true
  failure.value = undefined
  try {
    await undoMerge(entry.id)
    // Marked in place: reloading would lose the operator's position in a long history.
    log.items.value = log.items.value.map((item) => (
      item.id === entry.id ? { ...item, undone_at: new Date().toISOString(), decision: null } : item
    ))
    emit('undone')
  } catch (caught) {
    failure.value = { id: entry.id, problem: toProblem(caught) }
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="card" aria-labelledby="merge-history">
    <h2 id="merge-history" class="card__title">History</h2>
    <ErrorState v-if="log.error.value" :problem="log.error.value" retryable @retry="log.loadMore()" />
    <p v-else-if="log.done.value && !log.items.value.length" class="muted">
      Merges, splits, and decisions will be listed here, and can be undone.
    </p>
    <ul class="plain history">
      <li v-for="entry in log.items.value" :key="entry.id">
        <div class="history__text">
          <span :class="{ history__undone: entry.undone_at }">{{ summary(entry) }}</span>
          <span class="muted">
            {{ entry.subject }} · <LoggedAt :at="entry.performed_at" precision="exact" />
            <template v-if="entry.undone_at"> · undone</template>
          </span>
        </div>
        <button
          v-if="readonlyAccess === false && !entry.undone_at"
          type="button"
          :disabled="busy"
          :aria-label="`Undo: ${summary(entry)}`"
          @click="undo(entry)"
        >
          Undo
        </button>
        <ErrorState v-if="failure?.id === entry.id" :problem="failure.problem" />
      </li>
    </ul>
    <LoadingState v-if="log.loading.value" label="Loading history…" />
    <p v-else-if="!log.done.value && !log.error.value" class="actions">
      <button type="button" @click="log.loadMore()">Load more</button>
    </p>
  </section>
</template>

<style scoped>
.history > li {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2) var(--space-4);
  padding-block: var(--space-2);
}

.history > li + li {
  border-top: 1px solid var(--border);
}

.history__text {
  display: grid;
  min-width: 0;
  overflow-wrap: anywhere;
}

.history__undone {
  text-decoration: line-through;
}
</style>
