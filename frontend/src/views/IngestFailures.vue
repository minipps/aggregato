<script setup lang="ts">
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
import { sentence } from '@/labels'

const failures = usePaged<IngestFailure>(() => readonlyAccess.value === false
  ? ingestFailures()
  : { next: async () => ({ items: [], done: true }) })
const busy = ref<number | null>(null)
const refused = ref<{ id: number; problem: Problem } | undefined>()
watch(readonlyAccess, (canReadPayloads) => {
  if (canReadPayloads === false) void failures.restart()
})
async function replay(id: number): Promise<void> {
  if (readonlyAccess.value !== false || busy.value !== null) return
  busy.value = id
  refused.value = undefined
  try {
    await replayFailure(id)
    await failures.restart()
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
    <div class="bento">
      <section class="card card--accent span-3">
        <div class="card__head">
          <span class="card__icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
              <path d="M12 8v5m0 3h.01M10.3 3.9 2.6 17a2 2 0 0 0 1.7 3h15.4a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z" />
            </svg>
          </span>
          <h1>Failed records</h1>
        </div>
        <p>Records a provider handed over that could not be stored. The payload is kept so it can be replayed.</p>
      </section>

      <section class="card" aria-labelledby="failures-count">
        <p id="failures-count" class="metric-label">Retained</p>
        <p class="metric">{{ readonlyAccess === false ? failures.items.value.length : '—' }}</p>
      </section>
    </div>

    <EmptyState
      v-if="readonlyAccess !== false"
      title="Operator access required"
      detail="Ingest failure payloads are available only to an operator."
    />
    <PagedList v-else :page="failures" loading="Loading failed records…">
      <template #default="{ items }">
        <ul class="bento">
          <!-- Newest failure across the full row; the rest pair up two to a row. -->
          <li v-for="(failure, index) in items" :key="failure.id" :class="['card', index === 0 ? 'span-4' : 'span-2']">
            <h2 class="card__title">{{ providerName(failure.provider_id) }} · {{ sentence(failure.stage) }}</h2>
            <p class="note note--danger">{{ failure.error }}</p>
            <details>
              <summary>Stored payload</summary>
              <pre>{{ JSON.stringify(failure.raw_payload, null, 2) }}</pre>
            </details>
            <p class="actions">
              <button type="button" :disabled="busy !== null" @click="replay(failure.id)">Replay after provider fix</button>
            </p>
            <ErrorState v-if="refused?.id === failure.id" :problem="refused.problem" />
          </li>
        </ul>
      </template>
      <template #empty><EmptyState title="Nothing to replay" detail="No record is waiting to be retried." /></template>
    </PagedList>
  </section>
</template>
