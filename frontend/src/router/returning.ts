/** Lists that are still there, at the same place, when the reader goes back to them. */

import { onActivated, onDeactivated } from 'vue'
import type { Router } from 'vue-router'

import { changedSince } from '@/api/client'

/** Pages kept alive while another one is open, by component name. */
export const KEPT_PAGES = ['Log', 'Library', 'Creators']

let returned = false

/** Tell the browser's back and forward buttons apart from a link. */
export function watchReturns(router: Router): void {
  let popped = false
  router.options.history.listen((_to, _from, info) => { popped = info.type === 'pop' })
  router.afterEach(() => {
    returned = popped
    popped = false
  })
}

/**
 * Read a kept page again when it is opened anew, or when something was changed in the meantime.
 *
 * Going back to it leaves it alone: reading it again would shorten the list the reader was in.
 */
export function useKeptPage(reload: () => unknown): void {
  let left: number | undefined
  onDeactivated(() => { left = Date.now() })
  onActivated(() => {
    if (left !== undefined && (!returned || changedSince(left))) reload()
  })
}
