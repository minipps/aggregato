<script setup lang="ts">
/** The platforms the archive reads from, and those it could. */

import { computed, onUnmounted, ref, watch } from 'vue'

import { refreshAttention } from '@/api/attention'
import { providers, setProviderEnabled, syncProvider, toProblem } from '@/api/client'
import { checkConnection } from '@/api/connection'
import { readonlyAccess } from '@/api/session'
import { useSyncStream } from '@/api/syncStream'
import type { Provider } from '@/api/types'
import { useRequest } from '@/api/useApi'
import AppIcon from '@/components/AppIcon.vue'
import ErrorState from '@/components/ErrorState.vue'
import ImportDialog from '@/components/ImportDialog.vue'
import LoadingState from '@/components/LoadingState.vue'
import ProviderRow from '@/components/ProviderRow.vue'
import ProviderSetup from '@/components/ProviderSetup.vue'
import { MEDIA_TYPES, listed } from '@/labels'

const list = useRequest(providers)
const stream = useSyncStream()
const leaving = new AbortController()
onUnmounted(() => leaving.abort())

const byName = (a: Provider, b: Provider): number => a.name.localeCompare(b.name)
/** One that lost its settings was in use, and stays among the others to be repaired. */
const inUse = (one: Provider): boolean => one.enabled || one.status === 'misconfigured'
const connected = computed(() => (list.data.value ?? []).filter(inUse).toSorted(byName))
const available = computed(() => (list.data.value ?? []).filter((one) => !inUse(one)).toSorted(byName))

const busy = ref<string>()
const notices = ref<Record<string, string>>({})
const dialog = ref<{ kind: 'setup' | 'import'; provider: Provider } | undefined>()

const running = computed(() => (stream.snapshot.value?.runs ?? []).filter((run) => run.status === 'running'))
watch(() => running.value.map(({ id }) => id), (now, before) => {
  if (before.some((id) => !now.includes(id))) refresh()
})

function refresh(): void {
  void list.reload()
  void refreshAttention()
}

/** Do one thing to one provider, and say beside it what came of it. */
async function act(id: string, doing: string, action: () => Promise<string>): Promise<void> {
  if (busy.value) return
  busy.value = id
  notices.value = { [id]: doing }
  try {
    const done = await action()
    notices.value = { [id]: done }
  } catch (caught) {
    const problem = toProblem(caught)
    notices.value = { [id]: problem.detail ?? problem.title }
  } finally {
    busy.value = undefined
    refresh()
  }
}

function sync(id: string, mode: 'incremental' | 'full'): Promise<void> {
  return act(id, 'Asking for a sync…', async () => {
    await syncProvider(id, mode)
    return 'The sync starts in a moment.'
  })
}

function check(id: string): Promise<void> {
  return act(id, 'Trying the connection…', async () => {
    const found = await checkConnection(id, leaving.signal)
    if (!found) return 'No answer yet. Is the sync worker running?'
    return found.status === 'success' ? 'The connection works.' : `The connection failed: ${found.detail ?? 'no reason given.'}`
  })
}

function disable(id: string): Promise<void> {
  return act(id, 'Turning off…', async () => {
    await setProviderEnabled(id, false)
    return ''
  })
}

function imported(id: string): void {
  dialog.value = undefined
  notices.value = { [id]: 'The import starts in a moment.' }
  refresh()
}
</script>

<template>
  <section>
    <header class="page-head"><h1>Providers</h1></header>

    <LoadingState v-if="list.loading.value" label="Loading providers…" />
    <ErrorState v-else-if="list.error.value" :problem="list.error.value" retryable @retry="list.reload()" />
    <template v-else>
      <section aria-labelledby="connected-heading">
        <h2 id="connected-heading">Connected</h2>
        <ul v-if="connected.length" class="card connected">
          <ProviderRow
            v-for="provider in connected"
            :key="provider.id"
            :provider="provider"
            :live="stream.snapshot.value?.providers.find(({ id }) => id === provider.id)"
            :run="running.find((run) => run.provider_id === provider.id)"
            :busy="busy !== undefined"
            :notice="notices[provider.id]"
            @sync="(mode) => sync(provider.id, mode)"
            @check="check(provider.id)"
            @disable="disable(provider.id)"
            @settings="dialog = { kind: 'setup', provider }"
            @import="dialog = { kind: 'import', provider }"
          />
        </ul>
        <p v-else class="muted">None yet. Choose one below to start your archive.</p>
      </section>

      <section v-if="available.length && readonlyAccess === false" aria-labelledby="available-heading">
        <h2 id="available-heading">Available</h2>
        <ul class="available">
          <li v-for="provider in available" :key="provider.id" class="card">
            <div>
              <h3>{{ provider.name }}</h3>
              <p class="muted">{{ listed(provider.media_types.map((type) => MEDIA_TYPES[type].many)) }}</p>
              <p v-if="!provider.reviewed"><span class="badge badge--warn">Unreviewed</span></p>
            </div>
            <span class="available__types" aria-hidden="true">
              <AppIcon v-for="type in provider.media_types" :key="type" :name="type" :style="{ color: `var(--type-${type})` }" />
            </span>
            <button type="button" :aria-label="`Connect ${provider.name}`" @click="dialog = { kind: 'setup', provider }">Connect</button>
          </li>
        </ul>
      </section>
    </template>

    <ProviderSetup
      v-if="dialog?.kind === 'setup'"
      :key="dialog.provider.id"
      :provider="dialog.provider"
      @changed="refresh"
      @close="dialog = undefined"
    />
    <ImportDialog
      v-if="dialog?.kind === 'import'"
      :provider="dialog.provider"
      @queued="imported(dialog.provider.id)"
      @close="dialog = undefined"
    />
  </section>
</template>

<style scoped>
.connected {
  gap: 0;
  margin: 0;
  padding-block: var(--space-2);
  list-style: none;
}

.available {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 18rem), 1fr));
  gap: var(--gap);
  margin: 0;
  padding: 0;
  list-style: none;
}

.available li {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: end;
}

.available li > div {
  grid-column: 1 / -1;
}

.available h3 {
  margin: 0;
  font-size: 1.05rem;
}

.available__types {
  display: flex;
  gap: var(--space-2);
}
</style>
