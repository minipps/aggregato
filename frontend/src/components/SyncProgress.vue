<script setup lang="ts">
/** How far a running sync is. Only its steps are announced, not every record. */
import { computed } from 'vue'

import type { SyncRun } from '@/api/types'
import { providerName } from '@/api/providerNames'
import { RUN_PHASES, counted } from '@/labels'

const props = defineProps<{ run: SyncRun }>()

const percent = computed(() => props.run.progress_percent ?? undefined)
const amount = computed(() => {
  if (percent.value === undefined) return `${counted(props.run.items_seen, 'record')} so far`
  const total = props.run.progress_total
  return total ? `${percent.value}% of ${counted(total, 'record')}` : `${percent.value}%`
})
</script>

<template>
  <div class="progress">
    <p><span role="status">{{ RUN_PHASES[run.phase] }}</span> · {{ amount }}</p>
    <progress max="100" :value="percent" :aria-label="`${providerName(run.provider_id)} sync`" />
  </div>
</template>

<style scoped>
.progress {
  display: grid;
  gap: var(--space-2);
}

.progress p {
  margin: 0;
  font-variant-numeric: tabular-nums;
}

progress {
  width: min(100%, 24rem);
  height: 0.4rem;
}
</style>
