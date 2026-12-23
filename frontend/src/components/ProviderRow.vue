<script setup lang="ts">
/** One connected provider: whether it works, what it is doing, and what can be done about it. */
import { computed } from 'vue'

import { readonlyAccess } from '@/api/session'
import type { Provider, SyncProviderState, SyncRun } from '@/api/types'
import ActionMenu from '@/components/ActionMenu.vue'
import ProviderStatus from '@/components/ProviderStatus.vue'
import TimeAgo from '@/components/TimeAgo.vue'
import { RUN_PHASES, counted } from '@/labels'

const props = defineProps<{
  provider: Provider
  /** What the scheduler says about it now, newer than `provider`. */
  live: SyncProviderState | undefined
  run: SyncRun | undefined
  busy: boolean
  /** What came of the last action on it. */
  notice: string | undefined
}>()
const emit = defineEmits<{ sync: [mode: 'incremental' | 'full']; settings: []; check: []; import: []; disable: [] }>()

const status = computed(() => (props.run ? 'syncing' : props.live?.status ?? props.provider.status))
const failing = computed(() => status.value === 'degraded' || status.value === 'misconfigured')
const queued = computed(() => !props.run && Boolean(props.live?.requested_mode))
const nextRun = computed(() => props.live?.next_run_at ?? props.provider.next_run_at)
/** Syncing again cannot help while its settings are the reason. */
const settingsFirst = computed(() =>
  failing.value && (status.value === 'misconfigured' || props.provider.last_error?.error_class === 'auth'),
)
</script>

<template>
  <li class="provider">
    <div class="provider__body">
      <h3>
        {{ provider.name }}
        <ProviderStatus :status="status" />
        <span v-if="!provider.reviewed" class="badge badge--warn" title="Not part of Aggregato">Unreviewed</span>
      </h3>

      <template v-if="run">
        <p>
          {{ RUN_PHASES[run.phase] }} ·
          {{ typeof run.progress_percent === 'number' ? `${run.progress_percent}%` : counted(run.items_seen, 'record') }}
        </p>
        <progress
          max="100"
          :value="run.progress_percent ?? undefined"
          :aria-label="`${provider.name} sync`"
        />
      </template>
      <template v-else>
        <p v-if="failing && provider.last_error" class="provider__error">
          {{ provider.last_error.action_required ?? provider.last_error.message }}
        </p>
        <p v-if="failing && provider.last_error?.action_required && provider.last_error.message" class="muted">
          {{ provider.last_error.message }}
        </p>
        <p class="muted">
          <template v-if="provider.last_success_at">Last synced <TimeAgo :at="provider.last_success_at" /></template>
          <template v-else>Not synced yet</template>
          <template v-if="queued"> · waiting to start</template>
          <template v-else-if="nextRun"> · next <TimeAgo :at="nextRun" /></template>
        </p>
      </template>
      <p role="status" class="provider__notice">{{ notice }}</p>
    </div>

    <div v-if="readonlyAccess === false" class="provider__actions">
      <button v-if="settingsFirst" type="button" class="primary" @click="emit('settings')">Fix settings</button>
      <button v-else type="button" :disabled="busy || queued || status === 'syncing'" @click="emit('sync', 'incremental')">
        {{ status === 'syncing' ? 'Syncing…' : 'Sync now' }}
      </button>
      <ActionMenu :label="`More for ${provider.name}`">
        <button type="button" @click="emit('settings')">Settings</button>
        <button type="button" :disabled="busy || queued || status === 'syncing'" @click="emit('check')">Check the connection</button>
        <button type="button" :disabled="busy || queued || status === 'syncing'" @click="emit('sync', 'full')">
          Sync everything again
          <small>Reads its whole history, not only what is new</small>
        </button>
        <button v-if="provider.capabilities.includes('file_import')" type="button" :disabled="busy" @click="emit('import')">Import a file</button>
        <RouterLink :to="{ name: 'sync-history', query: { provider: provider.id } }">Sync history</RouterLink>
        <button type="button" :disabled="busy" @click="emit('disable')">
          Turn off
          <small>What it logged stays in the archive</small>
        </button>
      </ActionMenu>
    </div>
  </li>
</template>

<style scoped>
.provider {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  padding: var(--space-4) 0;
}

.provider + .provider {
  border-top: 1px solid var(--border);
}

.provider__body {
  display: grid;
  flex: 1;
  gap: var(--space-1);
  min-width: 0;
}

.provider p {
  margin: 0;
  overflow-wrap: anywhere;
}

h3 {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2);
  margin: 0;
  font-size: 1.05rem;
}

progress {
  width: min(100%, 24rem);
  height: 0.4rem;
}

.provider__error {
  color: var(--danger);
}

.provider__notice:empty {
  display: none;
}

.provider__actions {
  display: flex;
  gap: var(--space-2);
}

small {
  color: var(--text-muted);
  font-size: 0.8rem;
  font-weight: 400;
}

@media (max-width: 40rem) {
  .provider {
    flex-direction: column;
    align-items: stretch;
    gap: var(--space-3);
  }
}
</style>
