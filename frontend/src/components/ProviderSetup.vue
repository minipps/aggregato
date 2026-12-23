<script setup lang="ts">
/**
 * Connect a provider, or change the settings of a connected one.
 *
 * Settings are saved and tried before the provider is turned on, so a wrong one is found here and
 * not by a failing sync.
 */
import { computed, onUnmounted, ref } from 'vue'

import { providerConfigSchema, setProviderEnabled, toProblem, updateProviderConfig } from '@/api/client'
import { checkConnection } from '@/api/connection'
import type { Problem, Provider } from '@/api/types'
import { useRequest } from '@/api/useApi'
import ErrorState from '@/components/ErrorState.vue'
import LoadingState from '@/components/LoadingState.vue'
import ModalDialog from '@/components/ModalDialog.vue'
import SchemaForm from '@/components/SchemaForm.vue'
import { MEDIA_TYPES, listed } from '@/labels'

type Values = Record<string, string | number | boolean | null>

const props = defineProps<{ provider: Provider }>()
/** `changed` after anything was saved, `close` when the reader is done. */
const emit = defineEmits<{ changed: []; close: [] }>()

/** Whether this began as setting up, whatever has become of the provider since. */
const connecting = !props.provider.enabled
const pinned = Boolean(props.provider.file_pinned_settings?.length)

const schema = useRequest(() => providerConfigSchema(props.provider.id))
const values = ref<Values>({ ...props.provider.current_settings } as Values)
const step = ref<'settings' | 'saving' | 'checking' | 'refused' | 'silent' | 'done'>('settings')
const refusal = ref('')
const problem = ref<Problem | undefined>()
const leaving = new AbortController()
onUnmounted(() => leaving.abort())

const working = computed(() => step.value === 'saving' || step.value === 'checking')
const brings = computed(() => {
  const { media_types: types, capabilities } = props.provider
  const extras = [
    capabilities.includes('has_ratings') ? 'ratings' : '',
    capabilities.includes('has_reviews') ? 'reviews' : '',
    capabilities.includes('now_playing') ? 'what is playing now' : '',
  ].filter(Boolean)
  // How far back that goes is up to the platform.
  const reach = capabilities.includes('backfill') ? 'history' : 'new activity'
  return `${listed(types.map((type) => MEDIA_TYPES[type].many))} · Brings in ${listed([reach, ...extras])}`
})

async function attempt(action: () => Promise<void>): Promise<void> {
  problem.value = undefined
  try {
    await action()
  } catch (caught) {
    problem.value = toProblem(caught)
    step.value = 'settings'
  }
}

function save(): Promise<void> {
  if (working.value) return Promise.resolve()
  return attempt(async () => {
    step.value = 'saving'
    if (!pinned) {
      const required = schema.data.value?.required ?? []
      // Emptying an optional field means "use the default", which the API spells as null.
      await updateProviderConfig(props.provider.id, Object.fromEntries(
        Object.entries(values.value).map(
          ([name, value]) => [name, value === '' && !required.includes(name) ? null : value],
        ),
      ))
      emit('changed')
    }
    step.value = 'checking'
    const check = await checkConnection(props.provider.id, leaving.signal)
    if (leaving.signal.aborted) return
    if (!check) step.value = 'silent'
    else if (check.status === 'success') await connect()
    else {
      refusal.value = check.detail ?? 'The provider gave no reason.'
      step.value = 'refused'
    }
  })
}

async function connect(): Promise<void> {
  if (connecting) {
    const { enabled, last_error: error } = await setProviderEnabled(props.provider.id, true)
    if (!enabled) throw new Error(error?.message ?? 'The provider could not be turned on.')
  }
  step.value = 'done'
  emit('changed')
}
</script>

<template>
  <ModalDialog :title="connecting ? `Connect ${provider.name}` : `${provider.name} settings`" @close="emit('close')">
    <div v-if="step === 'done'" class="setup" role="status">
      <p class="note note--ok">
        {{ connecting ? `${provider.name} is connected, and its first sync is starting.` : 'Saved. The connection works.' }}
      </p>
      <p class="actions"><button type="button" class="primary" @click="emit('close')">Done</button></p>
    </div>

    <div v-else class="setup">
      <template v-if="connecting">
        <p>{{ brings }}</p>
        <p v-if="!provider.reviewed" class="note note--warn">
          This provider is not part of Aggregato. Read its code before you give it access to an account.
        </p>
        <p v-if="provider.acquisition === 'scrape'" class="note note--warn">
          It reads the web pages of the platform, which may limit or block that. Use only an account of your own.
        </p>
      </template>

      <p v-if="pinned" class="note">
        The configuration file sets {{ listed(provider.file_pinned_settings ?? []) }}. Change them there.
      </p>
      <LoadingState v-if="schema.loading.value" label="Loading settings…" />
      <ErrorState v-else-if="schema.error.value" :problem="schema.error.value" retryable @retry="schema.reload()" />
      <SchemaForm
        v-else-if="schema.data.value"
        v-model="values"
        :schema="schema.data.value"
        :saved="provider.saved_secret_settings"
        :disabled="working || pinned"
        @submit="save"
      >
        <div role="status">
          <p v-if="working">{{ step === 'saving' ? 'Saving…' : 'Trying the connection. This can take a minute…' }}</p>
          <div v-else-if="step === 'refused'" class="note note--danger">
            <p class="note__title">The connection does not work yet</p>
            <p>{{ refusal }}</p>
          </div>
          <div v-else-if="step === 'silent'" class="note note--warn">
            <p class="note__title">No answer yet</p>
            <p>The settings are saved, but the sync worker did not try them. Is it running?</p>
          </div>
        </div>
        <ErrorState v-if="problem" :problem="problem" />
        <p class="actions">
          <button type="submit" :disabled="working">{{ connecting ? 'Check and connect' : pinned ? 'Check' : 'Save and check' }}</button>
          <button v-if="connecting && (step === 'refused' || step === 'silent')" type="button" @click="attempt(connect)">
            Connect anyway
          </button>
          <button type="button" @click="emit('close')">{{ working ? 'Close' : 'Cancel' }}</button>
        </p>
      </SchemaForm>
    </div>
  </ModalDialog>
</template>

<style scoped>
.setup {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: var(--space-4);
}
</style>
