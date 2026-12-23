<script setup lang="ts">
/** Bring a file exported from a platform into the archive. */
import { ref } from 'vue'

import { importProviderFile, toProblem } from '@/api/client'
import type { Problem, Provider } from '@/api/types'
import ErrorState from '@/components/ErrorState.vue'
import ModalDialog from '@/components/ModalDialog.vue'

const props = defineProps<{ provider: Provider }>()
const emit = defineEmits<{ queued: []; close: [] }>()

const file = ref<File | undefined>()
const uploading = ref(false)
const problem = ref<Problem | undefined>()

async function upload(): Promise<void> {
  if (!file.value || uploading.value) return
  uploading.value = true
  problem.value = undefined
  try {
    await importProviderFile(props.provider.id, file.value)
    emit('queued')
  } catch (caught) {
    problem.value = toProblem(caught)
  } finally {
    uploading.value = false
  }
}
</script>

<template>
  <ModalDialog :title="`Import into ${provider.name}`" :busy="uploading" @close="emit('close')">
    <form class="import" @submit.prevent="upload">
      <label for="import-file">The file you exported, as CSV, RSS, or XML</label>
      <input
        id="import-file"
        type="file"
        accept=".csv,.rss,.xml,text/csv,application/rss+xml,application/xml,text/xml"
        required
        :disabled="uploading"
        @change="file = ($event.target as HTMLInputElement).files?.[0]"
      />
      <ErrorState v-if="problem" :problem="problem" />
      <p class="actions">
        <button type="submit" :disabled="!file || uploading">{{ uploading ? 'Uploading…' : 'Import' }}</button>
        <button type="button" :disabled="uploading" @click="emit('close')">Cancel</button>
      </p>
    </form>
  </ModalDialog>
</template>

<style scoped>
.import {
  display: grid;
  gap: var(--space-3);
}
</style>
