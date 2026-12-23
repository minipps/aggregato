/** The syncs that run right now, for the pages that show them. */

import { computed, watch } from 'vue'

import { useSyncStream } from './syncStream'

/** Follow the scheduler. `ended` is called when a sync has ended and its records can be read. */
export function useSyncs(ended: () => void) {
  const { snapshot } = useSyncStream()
  const running = computed(() => (snapshot.value?.runs ?? []).filter((run) => run.status === 'running'))
  watch(() => running.value.map(({ id }) => id), (now, before) => {
    if (before.some((id) => !now.includes(id))) ended()
  })
  return { snapshot, running }
}
