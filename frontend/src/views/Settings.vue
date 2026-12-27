<script setup lang="ts">
/** What the archive keeps, how much room it takes, and a copy to take away. */
import { ref } from 'vue'

import { archiveSettings, downloadArchive, toProblem, updateArchiveSettings } from '@/api/client'
import { readonlyAccess } from '@/api/session'
import type { ArchiveSettings, Problem } from '@/api/types'
import { useRequest } from '@/api/useApi'
import ErrorState from '@/components/ErrorState.vue'
import LoadingState from '@/components/LoadingState.vue'
import { fileSize } from '@/labels'
import { theme, type Theme } from '@/theme'

type Days = 'success_run_retention_days' | 'failure_run_retention_days' | 'raw_payload_retention_days'

const KEPT: { name: Days; label: string }[] = [
  { name: 'success_run_retention_days', label: 'Syncs that succeeded' },
  { name: 'failure_run_retention_days', label: 'Syncs that failed' },
  { name: 'raw_payload_retention_days', label: 'Failed records, once stored' },
]

const THEMES: { value: Theme; label: string }[] = [
  { value: '', label: 'Like this device' },
  { value: 'light', label: 'Light' },
  { value: 'dark', label: 'Dark' },
]

const state = useRequest(async () => ({ ...(await archiveSettings()) }))
/** What is being done, and in which card its outcome is shown. */
const busy = ref<'saving' | 'downloading' | undefined>()
const saved = ref(false)
const problem = ref<{ of: 'saving' | 'downloading'; problem: Problem } | undefined>()

async function run(what: 'saving' | 'downloading', action: () => Promise<void>): Promise<void> {
  if (busy.value || readonlyAccess.value !== false) return
  busy.value = what
  problem.value = undefined
  saved.value = false
  try {
    await action()
  } catch (caught) {
    problem.value = { of: what, problem: toProblem(caught) }
  } finally {
    busy.value = undefined
  }
}

function save(settings: ArchiveSettings): Promise<void> {
  return run('saving', async () => {
    state.data.value = await updateArchiveSettings({
      raw_payload_retention_days: settings.raw_payload_retention_days,
      success_run_retention_days: settings.success_run_retention_days,
      failure_run_retention_days: settings.failure_run_retention_days,
      ...(settings.image_cache_configured_enabled && { image_cache_enabled: settings.image_cache_enabled }),
    })
    saved.value = true
  })
}
</script>

<template>
  <section>
    <header class="page-head"><h1>Settings</h1></header>

    <fieldset class="card settings__theme">
      <legend class="visually-hidden">Appearance</legend>
      <h2 aria-hidden="true">Appearance</h2>
      <div class="settings__choices">
        <label v-for="choice in THEMES" :key="choice.value">
          <input v-model="theme" class="visually-hidden" type="radio" name="theme" :value="choice.value"> {{ choice.label }}
        </label>
      </div>
      <p class="muted">For this browser only.</p>
    </fieldset>

    <LoadingState v-if="state.loading.value" label="Loading settings…" />
    <ErrorState v-else-if="state.error.value" :problem="state.error.value" retryable @retry="state.reload()" />
    <div v-else-if="state.data.value" class="settings">
      <form class="card" @submit.prevent="save(state.data.value)">
        <!-- A native disabled fieldset covers every control inside it, now and when one is added. -->
        <fieldset :disabled="readonlyAccess !== false">
          <legend>Clean up after</legend>
          <label v-for="{ name, label } in KEPT" :key="name" class="settings__days">
            {{ label }}
            <span><input v-model.number="state.data.value[name]" type="number" min="0" required> days</span>
          </label>
          <p class="muted">Your log, ratings, and reviews are never cleaned up.</p>
        </fieldset>

        <fieldset :disabled="readonlyAccess !== false" class="subsection">
          <legend class="visually-hidden">Covers</legend>
          <label>
            <input v-model="state.data.value.image_cache_enabled" type="checkbox" :disabled="!state.data.value.image_cache_configured_enabled">
            Download covers and keep them here
          </label>
          <p v-if="!state.data.value.image_cache_configured_enabled" class="note note--warn">
            The server's configuration turns this off. Set image_cache_enabled: true there to change it.
          </p>
          <p v-else-if="!state.data.value.image_cache_enabled" class="note note--warn" role="status">
            Works are shown without covers then, and those downloaded so far are deleted.
          </p>
        </fieldset>

        <ErrorState v-if="problem?.of === 'saving'" :problem="problem.problem" />
        <div v-if="readonlyAccess === false" class="actions">
          <button type="submit" :disabled="busy !== undefined">{{ busy === 'saving' ? 'Saving…' : 'Save' }}</button>
          <p role="status">{{ saved ? 'Saved.' : '' }}</p>
        </div>
      </form>

      <div class="settings__aside">
        <section class="card" aria-labelledby="storage-heading">
          <h2 id="storage-heading">Storage</h2>
          <dl class="pairs">
            <dt>Database</dt><dd>{{ fileSize(state.data.value.storage.database_bytes) }}</dd>
            <dt>of which records as sent, about</dt><dd>{{ fileSize(state.data.value.storage.raw_payload_bytes) }}</dd>
            <dt>Covers</dt><dd>{{ fileSize(state.data.value.storage.image_cache_bytes) }}</dd>
          </dl>
        </section>

        <section class="card" aria-labelledby="backup-heading">
          <h2 id="backup-heading">Backup</h2>
          <template v-if="state.data.value.backup_supported">
            <p>
              One file with your whole archive and its covers. It has no passwords or tokens in it, but it does have your
              history, so keep it private.
            </p>
            <ErrorState v-if="problem?.of === 'downloading'" :problem="problem.problem" />
            <p v-if="readonlyAccess === false" class="actions">
              <button type="button" :disabled="busy !== undefined" @click="run('downloading', downloadArchive)">
                {{ busy === 'downloading' ? 'Preparing…' : 'Download backup' }}
              </button>
            </p>
            <p v-else class="muted">Only the owner can download it.</p>
          </template>
          <p v-else>
            This archive is in PostgreSQL. Back it up with PostgreSQL's own tools, and copy the folder of covers separately.
          </p>
        </section>
      </div>
    </div>
  </section>
</template>

<style scoped>
.settings {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 24rem), 1fr));
  align-items: start;
  gap: var(--gap);
}

.settings__aside {
  display: grid;
  gap: var(--gap);
}

.settings__choices {
  display: flex;
  align-self: start;
  gap: var(--space-1);
  padding: var(--space-1);
  border-radius: var(--radius-pill);
  background: var(--inset);
}

.settings__choices label {
  position: relative;
  min-height: 2.25rem;
  padding: 0 var(--space-4);
  border-radius: var(--radius-pill);
  color: var(--text-muted);
  font-size: var(--size-sm);
  font-weight: 600;
  cursor: pointer;
}

.settings__choices label:hover {
  color: var(--text);
}

/* The outline shows where the device's own colours replace the fill. */
.settings__choices label:has(:checked) {
  outline: 2px solid transparent;
  outline-offset: -2px;
  background: var(--surface-raised);
  color: var(--text);
}

.settings__choices label:has(:focus-visible) {
  outline: 2px solid var(--focus);
  outline-offset: 2px;
}

form fieldset {
  gap: var(--space-3);
  justify-items: stretch;
}

form legend {
  margin-bottom: var(--space-3);
  color: var(--text-label);
  font-family: var(--font-round);
  font-size: var(--size-lg);
  font-weight: 700;
}

.settings__days {
  justify-content: space-between;
}

.settings__days span {
  display: flex;
  flex: none;
  align-items: center;
  gap: var(--space-2);
  color: var(--text-muted);
}

.settings__days input {
  width: 6rem;
  text-align: right;
}

.actions {
  align-items: center;
}
</style>
