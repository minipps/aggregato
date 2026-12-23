<script setup lang="ts">
/** What every sync did, newest first, with those that run now on top. */

import { computed, ref } from 'vue'

import { providers, syncRunDiagnostics, syncRuns, toProblem } from '@/api/client'
import { providerName } from '@/api/providerNames'
import { readonlyAccess } from '@/api/session'
import { useSyncs } from '@/api/syncs'
import type { Problem, RunStatus, SyncRun, SyncRunDiagnostics } from '@/api/types'
import { usePaged, useRequest } from '@/api/useApi'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import LoadingState from '@/components/LoadingState.vue'
import LoggedAt from '@/components/LoggedAt.vue'
import PagedList from '@/components/PagedList.vue'
import SyncProgress from '@/components/SyncProgress.vue'
import { lasted } from '@/dates'
import { useAddressFilters } from '@/filters'
import { RUN_MODES, RUN_STATUSES, counted } from '@/labels'

const RESULTS: Record<string, { label: string; status?: RunStatus[] }> = {
  '': { label: 'All results' },
  problems: { label: 'With problems', status: ['failed', 'partial'] },
  success: { label: 'Succeeded', status: ['success'] },
}
const TONES: Partial<Record<RunStatus, string>> = {
  success: 'badge--ok',
  partial: 'badge--warn',
  failed: 'badge--danger',
}

const { filters, active, clear } = useAddressFilters({ provider: '', result: '' }, () => void history.restart())
const history = usePaged(() => {
  const status = RESULTS[filters.result]?.status
  return syncRuns({ ...(filters.provider && { provider: filters.provider }), ...(status && { status }) })
})
const { snapshot, running } = useSyncs(() => void history.restart())

/** Only what has synced or will: a provider never set up has no history. */
const installed = useRequest(providers)
const offered = computed(() =>
  (installed.data.value ?? []).filter(
    ({ id, enabled, last_success_at }) => enabled || last_success_at || id === filters.provider,
  ),
)
const chosen = (one: { provider_id: string }): boolean => !filters.provider || one.provider_id === filters.provider
const now = computed(() => (filters.result ? [] : running.value.filter(chosen)))
const waiting = computed(() =>
  filters.result
    ? []
    : (snapshot.value?.providers ?? []).filter(
        ({ id, requested_mode: mode }) =>
          mode && mode !== 'check' && chosen({ provider_id: id }) && !now.value.some((run) => run.provider_id === id),
      ),
)

/** What became of a run's records. Only a successful run has dealt with every one it saw. */
function summary(run: SyncRun): string {
  if (run.items_seen === 0) return run.status === 'success' ? 'Nothing new' : 'No records'
  const unchanged = run.items_seen - run.items_written - run.items_failed
  return [
    counted(run.items_seen, 'record'),
    `${run.items_written.toLocaleString()} written`,
    run.status === 'success' && unchanged > 0 ? `${unchanged.toLocaleString()} unchanged` : '',
    run.items_failed > 0 ? `${run.items_failed} could not be stored` : '',
  ].filter(Boolean).join(', ')
}

const details = ref<Record<number, SyncRunDiagnostics | Problem>>({})

async function open(run: SyncRun, event: Event): Promise<void> {
  const known = details.value[run.id]
  if (!(event.target as HTMLDetailsElement).open || (known && 'log' in known)) return
  const { [run.id]: _previous, ...others } = details.value
  details.value = others
  try {
    details.value[run.id] = await syncRunDiagnostics(run.provider_id, run.id)
  } catch (caught) {
    details.value[run.id] = toProblem(caught)
  }
}

function problemOf(run: SyncRun): Problem | undefined {
  const found = details.value[run.id]
  return found && 'title' in found ? found : undefined
}

function diagnosticsOf(run: SyncRun): SyncRunDiagnostics | undefined {
  const found = details.value[run.id]
  return found && 'run_id' in found ? found : undefined
}
</script>

<template>
  <section>
    <header class="page-head">
      <h1>Sync history</h1>
      <div class="filters">
        <select v-model="filters.provider" aria-label="Provider">
          <option value="">All providers</option>
          <option v-for="provider in offered" :key="provider.id" :value="provider.id">{{ provider.name }}</option>
        </select>
        <select v-model="filters.result" aria-label="Result">
          <option v-for="(result, key) in RESULTS" :key="key" :value="key">{{ result.label }}</option>
        </select>
      </div>
    </header>

    <ul v-if="now.length || waiting.length" class="card rows" aria-label="Running now">
      <li v-for="run in now" :key="run.id" class="run">
        <h2>{{ providerName(run.provider_id) }} <span class="muted">{{ RUN_MODES[run.mode] }}</span></h2>
        <SyncProgress :run="run" />
      </li>
      <li v-for="provider in waiting" :key="provider.id" class="run">
        <h2>{{ providerName(provider.id) }} <span class="muted">{{ RUN_MODES[provider.requested_mode!] }}</span></h2>
        <p class="muted">Waiting to start</p>
      </li>
    </ul>

    <PagedList :page="history" loading="Loading sync history…">
      <template #default="{ items }">
        <ol class="card rows">
          <li v-for="run in items.filter(({ status }) => status !== 'running')" :key="run.id" class="run">
            <h2>
              {{ providerName(run.provider_id) }}
              <span class="muted">{{ RUN_MODES[run.mode] }}<template v-if="run.attempt > 1">, attempt {{ run.attempt }}</template></span>
              <span :class="['badge', 'badge--dot', TONES[run.status]]">{{ RUN_STATUSES[run.status] }}</span>
            </h2>
            <p class="muted">
              <LoggedAt :at="run.started_at" precision="exact" />
              <template v-if="run.finished_at"> · took {{ lasted(run.started_at, run.finished_at) }}</template>
              · {{ summary(run) }}
            </p>
            <p v-if="run.error_message" class="run__error">{{ run.error_message }}</p>
            <details v-if="readonlyAccess === false" @toggle="open(run, $event)">
              <summary>Log</summary>
              <div class="run__details">
                <ErrorState v-if="problemOf(run)" :problem="problemOf(run)!" />
                <template v-else-if="diagnosticsOf(run)">
                  <pre>{{ diagnosticsOf(run)!.log || 'It wrote nothing to its log.' }}</pre>
                  <template v-if="diagnosticsOf(run)!.raw_responses.length">
                    <h3>Requests</h3>
                    <ul class="plain mono">
                      <li v-for="(response, index) in diagnosticsOf(run)!.raw_responses" :key="index">
                        {{ response.status }} {{ response.method }} {{ response.url }}
                      </li>
                    </ul>
                  </template>
                </template>
                <LoadingState v-else label="Loading the log…" />
              </div>
            </details>
          </li>
        </ol>
      </template>
      <template #empty>
        <EmptyState
          v-if="!now.length && !waiting.length"
          :title="active ? 'No sync matches' : 'No syncs yet'"
          :detail="active ? 'Choose another provider or result.' : 'Every sync is listed here once it starts.'"
        >
          <button v-if="active" type="button" @click="clear">Show all</button>
        </EmptyState>
      </template>
    </PagedList>
  </section>
</template>

<style scoped>
.run {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: var(--space-1);
}

.run h2 {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-1) var(--space-2);
  color: var(--text);
}

.run h2 .muted {
  font-weight: 400;
}

.run p {
  margin: 0;
  overflow-wrap: anywhere;
}

.run__error {
  color: var(--danger);
}

.run__details {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: var(--space-3);
  margin-top: var(--space-2);
}

.run__details h3 {
  margin: 0;
}

.run__details pre {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.run__details li {
  overflow-wrap: anywhere;
}
</style>
