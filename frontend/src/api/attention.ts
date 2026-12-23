/** How many things wait for the operator. The navigation shows it on every page. */

import { computed, shallowRef } from 'vue'

import { attention as fetchAttention } from './client'
import { readonlyAccess } from './session'
import type { Attention } from './types'

export const attention = shallowRef<Attention | undefined>(undefined)

export const attentionTotal = computed(() => {
  const waiting = attention.value
  return waiting ? waiting.providers + waiting.ingest_failures + waiting.resolutions : 0
})

/**
 * Count again. Never throws: a count that cannot be read is not worth an error on every page, so
 * the last known one stays.
 */
export async function refreshAttention(): Promise<void> {
  if (readonlyAccess.value !== false) {
    attention.value = undefined
    return
  }
  try {
    attention.value = await fetchAttention()
  } catch {
    // The page itself reports whatever is wrong.
  }
}
