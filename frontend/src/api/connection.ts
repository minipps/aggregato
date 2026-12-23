/** Ask the worker to try a provider's settings, and wait for its answer. */

import { checkProvider, providers } from './client'
import type { LastCheck, Provider } from './types'

const ASK_AGAIN_MS = 2000
const PATIENCE_MS = 5 * 60 * 1000

/**
 * Resolves to the finished check, or to nothing when the worker has not answered within five
 * minutes or `signal` was aborted. Rejects when the check itself could not be queued.
 */
export async function checkConnection(id: string, signal: AbortSignal): Promise<LastCheck | undefined> {
  const { lineage_id } = await checkProvider(id)
  for (let waited = 0; waited < PATIENCE_MS && !signal.aborted; waited += ASK_AGAIN_MS) {
    await new Promise((resolve) => { setTimeout(resolve, ASK_AGAIN_MS) })
    if (signal.aborted) break
    let found: Provider | undefined
    try {
      found = (await providers()).find((provider) => provider.id === id)
    } catch {
      // The question stands: one failed request is no answer.
      continue
    }
    if (found?.last_check?.lineage_id === lineage_id && found.last_check.status !== 'pending') return found.last_check
  }
  return undefined
}
