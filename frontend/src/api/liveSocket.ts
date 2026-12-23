/** One of the API's websockets: read-only, reconnecting, and tied to the current session. */

import { onMounted, onUnmounted, ref, shallowRef, watch, type Ref, type ShallowRef } from 'vue'

import { sessionInfo } from './session'

const RECONNECT_DELAY_MS = 3000

export interface LiveSocket<T> {
  /** The latest message. It stays while reconnecting, and is dropped when the session changes. */
  message: ShallowRef<T | undefined>
  connected: Ref<boolean>
  /** Whether the last attempt ended in an error. */
  failed: Ref<boolean>
}

/**
 * Follow `path` while the component is mounted. Messages that `accepts` refuses are ignored.
 *
 * A public visitor has no credential the server would accept here, so none is opened for them.
 */
export function useLiveSocket<T>(path: string, accepts: (value: unknown) => value is T): LiveSocket<T> {
  const message = shallowRef<T | undefined>()
  const connected = ref(false)
  const failed = ref(false)
  let mounted = false
  let socket: WebSocket | undefined
  let retry: ReturnType<typeof setTimeout> | undefined

  function connect(): void {
    const allowed = sessionInfo.value !== undefined && sessionInfo.value.via !== 'public'
    if (!mounted || !allowed || socket || typeof WebSocket === 'undefined') return
    const scheme = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    const opened = new WebSocket(`${scheme}//${window.location.host}/api/v1${path}`)
    socket = opened
    // A socket that was let go can still report. Only the current one is listened to.
    opened.onopen = () => {
      if (socket !== opened) return
      connected.value = true
      failed.value = false
    }
    opened.onmessage = (event: MessageEvent<string>) => {
      if (socket !== opened) return
      let value: unknown
      try {
        value = JSON.parse(event.data)
      } catch {
        return
      }
      if (accepts(value)) message.value = value
    }
    opened.onerror = () => {
      if (socket !== opened) return
      failed.value = true
      opened.close()
    }
    opened.onclose = () => {
      if (socket !== opened) return
      socket = undefined
      connected.value = false
      retry = setTimeout(connect, RECONNECT_DELAY_MS)
    }
  }

  function drop(): void {
    clearTimeout(retry)
    const open = socket
    socket = undefined
    connected.value = false
    failed.value = false
    message.value = undefined
    open?.close()
  }

  watch(sessionInfo, () => {
    drop()
    connect()
  })
  onMounted(() => {
    mounted = true
    connect()
  })
  onUnmounted(() => {
    mounted = false
    drop()
  })

  return { message, connected, failed }
}
