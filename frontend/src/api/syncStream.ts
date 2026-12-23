/**
 * Live sync state shared by the operational views.
 *
 * The websocket is a read-only view of durable database state. Without it, whether a proxy blocks
 * it or the visitor is public, the same snapshot is read over HTTP every few seconds.
 */

import { computed, onMounted, onUnmounted, ref, watch, type ComputedRef, type Ref, type ShallowRef } from 'vue'

import { syncStatus, toProblem } from './client'
import { useLiveSocket } from './liveSocket'
import { sessionInfo } from './session'
import type { Problem, SyncSnapshot } from './types'

const FALLBACK_DELAY_MS = 5000

const SOCKET_PROBLEM: Problem = {
  type: 'about:blank',
  title: 'Live sync updates unavailable',
  status: 0,
  detail: 'The page will continue checking the sync status in the background.',
}

function isSnapshot(value: unknown): value is SyncSnapshot {
  return (
    typeof value === 'object' &&
    value !== null &&
    'type' in value &&
    value.type === 'snapshot' &&
    'providers' in value &&
    Array.isArray(value.providers) &&
    'runs' in value &&
    Array.isArray(value.runs)
  )
}

export function useSyncStream(): {
  snapshot: ShallowRef<SyncSnapshot | undefined>
  connected: Ref<boolean>
  error: ComputedRef<Problem | undefined>
} {
  const { message: snapshot, connected, failed } = useLiveSocket('/ws/sync', isSnapshot)
  const fallbackError = ref<Problem | undefined>()
  let mounted = false
  let reading = false
  let timer: ReturnType<typeof setTimeout> | undefined

  async function readInstead(): Promise<void> {
    clearTimeout(timer)
    if (!mounted || connected.value || reading) return
    reading = true
    const session = sessionInfo.value
    const wanted = (): boolean => mounted && !connected.value && session === sessionInfo.value
    try {
      const next = await syncStatus()
      if (wanted()) {
        snapshot.value = next
        fallbackError.value = undefined
      }
    } catch (caught) {
      if (wanted()) fallbackError.value = toProblem(caught)
    } finally {
      reading = false
      if (mounted && !connected.value) timer = setTimeout(() => void readInstead(), FALLBACK_DELAY_MS)
    }
  }

  watch(connected, (up) => {
    if (up) clearTimeout(timer)
    else void readInstead()
  })
  watch(sessionInfo, () => {
    fallbackError.value = undefined
    void readInstead()
  })
  onMounted(() => {
    mounted = true
    void readInstead()
  })
  onUnmounted(() => {
    mounted = false
    clearTimeout(timer)
  })

  const error = computed(() => {
    if (connected.value) return undefined
    return fallbackError.value ?? (failed.value ? SOCKET_PROBLEM : undefined)
  })
  return { snapshot, connected, error }
}
