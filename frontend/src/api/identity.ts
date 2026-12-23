/** Merging and splitting from a detail page: one change at a time, each with its undo. */

import { ref, type Ref } from 'vue'

import { toProblem, undoMerge } from './client'
import { readonlyAccess } from './session'
import type { Problem } from './types'

export interface IdentityChanges {
  busy: Ref<boolean>
  problem: Ref<Problem | undefined>
  /** What was done last. */
  notice: Ref<string>
  /** Whether the last change can still be undone from here. */
  undoable: Ref<boolean>
  /** Resolves to whether it worked. Nothing happens without permission or during another change. */
  change: (action: () => Promise<{ id: number }>, done: string) => Promise<boolean>
  undo: () => Promise<void>
}

/** `reload` reads the page's item again after every change. */
export function useIdentityChanges(reload: () => Promise<void>): IdentityChanges {
  const busy = ref(false)
  const problem = ref<Problem | undefined>()
  const notice = ref('')
  const undoable = ref(false)
  let last: number | undefined

  async function run(action: () => Promise<void>): Promise<boolean> {
    if (busy.value || readonlyAccess.value !== false) return false
    busy.value = true
    problem.value = undefined
    try {
      await action()
      await reload()
      return true
    } catch (caught) {
      problem.value = toProblem(caught)
      return false
    } finally {
      busy.value = false
    }
  }

  return {
    busy,
    problem,
    notice,
    undoable,
    change: (action, done) => run(async () => {
      last = (await action()).id
      notice.value = done
      undoable.value = true
    }),
    undo: async () => {
      const id = last
      if (id === undefined || !undoable.value) return
      await run(async () => {
        await undoMerge(id)
        notice.value = 'Undone.'
        undoable.value = false
      })
    },
  }
}
