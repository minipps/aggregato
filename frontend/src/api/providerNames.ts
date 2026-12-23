/** Display names for the provider ids that entries, runs, and failures carry. */

import { shallowRef } from 'vue'

import { providers } from './client'

const names = shallowRef<Record<string, string>>({})

/** Load the names once per page load. Without them, ids are shown. */
export async function loadProviderNames(): Promise<void> {
  try {
    names.value = Object.fromEntries((await providers()).map(({ id, name }) => [id, name]))
  } catch {
    // An id is still readable.
  }
}

/** The provider's own name, or its id while that is unknown or the provider is gone. */
export function providerName(id: string): string {
  return names.value[id] ?? id
}
