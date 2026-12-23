<script setup lang="ts">
import { computed, ref } from 'vue'

import { providerRuns, providers, syncRunDiagnostics } from '@/api/client'
import { readonlyAccess } from '@/api/session'
import { useSyncStream } from '@/api/syncStream'
import type { SyncRun } from '@/api/types'
import { usePaged, useRequest } from '@/api/useApi'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import LoadingState from '@/components/LoadingState.vue'
import LoggedAt from '@/components/LoggedAt.vue'
import SyncProgress from '@/components/SyncProgress.vue'
import { counted, RUN_MODES, RUN_STATUSES, sentence } from '@/labels'

const available = useRequest(providers)
const sync = useSyncStream()
const providerId = ref('')
// Nothing to page until a provider is chosen; asking anyway would request `/providers//runs`.
const history = usePaged(() =>
  providerId.value ? providerRuns(providerId.value) : { next: async () => ({ items: [], done: true }) },
)
const currentRun = computed(() =>
  sync.snapshot.value?.runs.find(
    (run) => run.provider_id === providerId.value && run.status === 'running',
  ),
)
const queued = computed(() =>
  sync.snapshot.value?.providers.find((provider) => provider.id === providerId.value)?.requested_mode,
)
const visibleRuns = computed(() => {
  const live = sync.snapshot.value?.runs.find((run) => run.provider_id === providerId.value)
  if (!live) return history.items.value
  const existing = history.items.value.findIndex((run) => run.id === live.id)
  if (existing < 0) return [live, ...history.items.value]
  return history.items.value.map((run, index) => (index === existing ? live : run))
})
const grouped = computed(() => {
  const groups = new Map<string, typeof visibleRuns.value>()
  for (const run of visibleRuns.value) groups.set(run.lineage_id, [...(groups.get(run.lineage_id) ?? []), run])
  return [...groups.values()]
})
const expanded = ref<number | null>(null)
const diagnostics = ref<Record<number, Awaited<ReturnType<typeof syncRunDiagnostics>>> >({})
const diagnosticError = ref<Record<number, string>>({})
async function showDiagnostics(run: (typeof visibleRuns.value)[number]): Promise<void> {
  if (readonlyAccess.value !== false) return
  if (expanded.value === run.id) { expanded.value = null; return }
  expanded.value = run.id
  if (diagnostics.value[run.id]) return
  try { diagnostics.value[run.id] = await syncRunDiagnostics(providerId.value, run.id) }
  catch (error) { diagnosticError.value[run.id] = error instanceof Error ? error.message : String(error) }
}

async function select(): Promise<void> { await history.restart() }

/** What became of a run's records. Only a successful run has dealt with every one it saw. */
function recordSummary(run: SyncRun): string {
  const unchanged = run.items_seen - run.items_written - run.items_failed
  return [
    `${run.items_seen} seen`,
    `${run.items_written} written`,
    ...(run.status === 'success' && unchanged > 0 ? [`${unchanged} unchanged`] : []),
    `${run.items_failed} failed`,
  ].join(', ')
}

/** Run outcomes share the badge tones used for provider status. */
const RUN_TONE: Record<string, string> = {
  success: 'badge--ok',
  running: 'badge--accent',
  partial: 'badge--warn',
  failed: 'badge--danger',
}
</script>

<template>
  <section>
    <div class="bento">
      <section class="card card--accent span-2">
        <div class="card__head">
          <span class="card__icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
              <path d="M4 9a8 8 0 0 1 13-2.5L20 9m0 6a8 8 0 0 1-13 2.5L4 15" />
              <path d="M20 4v5h-5M4 20v-5h5" />
            </svg>
          </span>
          <h1>Sync history</h1>
        </div>
        <p>Every attempt a provider has made, grouped by the run it retried.</p>
      </section>

      <form class="card span-2" @submit.prevent="select">
        <h2 class="visually-hidden">Choose a provider</h2>
        <div class="field">
          <label for="history-provider">Provider</label>
          <select id="history-provider" v-model="providerId" @change="select">
            <option value="">Choose a provider</option>
            <option v-for="provider in available.data.value ?? []" :key="provider.id" :value="provider.id">{{ provider.name }}</option>
          </select>
        </div>
        <p v-if="!providerId" class="muted">Choose a provider to inspect its sync attempts.</p>
      </form>
    </div>

    <template v-if="providerId">
      <section v-if="currentRun" class="card" aria-labelledby="current-sync-heading">
        <h2 id="current-sync-heading">Sync in progress</h2>
        <SyncProgress :run="currentRun" />
      </section>
      <p v-else-if="queued" class="card note" role="status">
        {{ RUN_MODES[queued] }} queued; waiting for the scheduler to start.
      </p>
      <LoadingState v-if="history.loading.value" label="Loading sync history…" />
      <ErrorState v-else-if="history.error.value" :problem="history.error.value" retryable @retry="history.loadMore()" />
      <EmptyState v-else-if="grouped.length === 0" title="No sync attempts" detail="Attempts appear here once this provider runs." />
      <p v-if="grouped.length > 0 && readonlyAccess !== false" class="muted">
        Run diagnostics are available to operators only.
      </p>
      <ol v-if="grouped.length > 0" class="bento">
        <!-- The newest lineage is usually the one being diagnosed, so it takes the full row; the
             rest pair up two to a row rather than stacking beside a row-spanning tile. -->
        <li
          v-for="(attempts, index) in grouped"
          :key="attempts[0]?.lineage_id"
          :class="['card', index === 0 ? 'span-4' : 'span-2']"
        >
          <h2 class="card__title">{{ RUN_MODES[attempts[0]!.mode] }} · {{ counted(attempts.length, 'attempt') }}</h2>
          <ul class="plain">
            <li v-for="run in attempts" :key="run.id">
              <button
                v-if="readonlyAccess === false"
                type="button"
                class="link-button"
                :aria-expanded="expanded === run.id"
                @click="showDiagnostics(run)"
              >
                <span :class="['badge', 'badge--dot', RUN_TONE[run.status]]">{{ RUN_STATUSES[run.status] }}</span> attempt {{ run.attempt }}
              </button>
              <template v-else><span :class="['badge', 'badge--dot', RUN_TONE[run.status]]">{{ RUN_STATUSES[run.status] }}</span> attempt {{ run.attempt }}</template> ·
              <LoggedAt :at="run.started_at" precision="exact" /> ·
              {{ recordSummary(run) }} ·
              {{ counted(run.checkpoint_count, 'checkpoint') }}
              <span v-if="run.phase !== 'finished' && run.phase !== 'failed'"> · {{ sentence(run.phase) }}</span>
              <p v-if="run.error_message" class="muted">{{ run.error_class }}: {{ run.error_message }}</p>
              <div v-if="expanded === run.id" class="diagnostics">
                <LoadingState v-if="!diagnostics[run.id] && !diagnosticError[run.id]" label="Loading diagnostics…" />
                <p v-if="diagnosticError[run.id]" class="error">{{ diagnosticError[run.id] }}</p>
                <template v-if="diagnostics[run.id]">
                  <h3>Full log</h3>
                  <pre>{{ diagnostics[run.id]!.log || 'No log output.' }}</pre>
                  <h3>Captured response metadata</h3>
                  <p v-if="diagnostics[run.id]!.raw_responses.length === 0" class="muted">No HTTP responses captured.</p>
                  <ul v-else class="plain">
                    <li v-for="(response, responseIndex) in diagnostics[run.id]!.raw_responses" :key="responseIndex">
                      {{ response.status }} {{ response.method }} {{ response.url }}
                    </li>
                  </ul>
                  <p class="muted">Response headers and bodies are withheld.</p>
                </template>
              </div>
            </li>
          </ul>
        </li>
      </ol>
      <p v-if="!history.done.value" class="actions">
        <button type="button" @click="history.loadMore()">Load more</button>
      </p>
    </template>
  </section>
</template>

<style scoped>
.link-button { display: inline-flex; align-items: center; gap: var(--space-2); font-weight: 600; }
.plain > li { padding: var(--space-2) 0; border-top: 1px solid var(--border); font-variant-numeric: tabular-nums; }
.plain > li:first-child { border-top: 0; padding-top: 0; }
.plain > li > p { margin-top: var(--space-1); }
</style>
