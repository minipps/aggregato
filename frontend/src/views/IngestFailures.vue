<script setup lang="ts">
/** Records a provider sent that could not be stored, kept until a retry works. */
import { ref, watch } from 'vue'

import { refreshAttention } from '@/api/attention'
import { ingestFailures, replayFailure, toProblem } from '@/api/client'
import { providerName } from '@/api/providerNames'
import { readonlyAccess } from '@/api/session'
import type { IngestFailure, Problem } from '@/api/types'
import { usePaged } from '@/api/useApi'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import PagedList from '@/components/PagedList.vue'
import TimeAgo from '@/components/TimeAgo.vue'

const STAGES: Record<IngestFailure['stage'], string> = {
  fetch: 'fetching it',
  validate: 'checking it',
  normalize: 'reading it',
  write: 'storing it',
}

const failures = usePaged<IngestFailure>(() => readonlyAccess.value === false
  ? ingestFailures()
  : { next: async () => ({ items: [], done: true }) })
const busy = ref<number | null>(null)
/** The records already waiting for another try. */
const queued = ref<number[]>([])
const refused = ref<{ id: number; problem: Problem } | undefined>()
watch(readonlyAccess, (canReadPayloads) => {
  if (canReadPayloads === false) void failures.restart()
})

async function retry(id: number): Promise<void> {
  if (readonlyAccess.value !== false || busy.value !== null) return
  busy.value = id
  refused.value = undefined
  try {
    await replayFailure(id)
    queued.value = [...queued.value, id]
    void refreshAttention()
  } catch (caught) {
    refused.value = { id, problem: toProblem(caught) }
  } finally {
    busy.value = null
  }
}
</script>

<template>
  <section>
    <header class="page-head"><h1>Failed records</h1></header>

    <EmptyState
      v-if="readonlyAccess !== false"
      title="Only for the owner"
      detail="Failed records hold what a provider sent, which can be private. Sign in with the full token to see them."
    />
    <PagedList v-else :page="failures" loading="Loading failed records…">
      <template #default="{ items }">
        <p class="muted failures__note">
          These could not be stored, so they are kept here. An update of Aggregato may be able to read them: try again after one.
        </p>
        <ul class="card rows">
          <li v-for="failure in items" :key="failure.id" class="failure">
            <h2>{{ providerName(failure.provider_id) }} <span class="muted">failed while {{ STAGES[failure.stage] }}, <TimeAgo :at="failure.created_at" /></span></h2>
            <p class="failure__error">{{ failure.error }}</p>
            <p v-if="queued.includes(failure.id)" role="status">Waiting for another try. It leaves this list once it is stored.</p>
            <ErrorState v-if="refused?.id === failure.id" :problem="refused.problem" />
            <details>
              <summary>What was sent</summary>
              <pre>{{ JSON.stringify(failure.raw_payload, null, 2) }}</pre>
            </details>
            <p class="actions">
              <button type="button" :disabled="busy !== null || queued.includes(failure.id)" @click="retry(failure.id)">Try again</button>
            </p>
          </li>
        </ul>
      </template>
      <template #empty><EmptyState title="No failed records" detail="Everything the providers sent has been stored." /></template>
    </PagedList>
  </section>
</template>

<style scoped>
.failure {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: var(--space-2);
}

.failures__note {
  margin: 0;
}

.failure h2 {
  color: var(--text);
}

.failure h2 .muted {
  font-weight: 450;
}

.failure p {
  margin: 0;
  overflow-wrap: anywhere;
}

.failure__error {
  color: var(--danger);
}

.failure pre {
  margin-top: var(--space-2);
}
</style>
