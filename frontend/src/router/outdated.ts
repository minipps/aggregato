/**
 * Recover a tab that was open during an upgrade.
 *
 * A release replaces the code-split files, so opening another page in an old tab fails to load it.
 * Loading that address afresh gets the new version.
 */
import type { Router } from 'vue-router'

const RELOADED_AT = 'aggregato-reloaded-at'
/** A file that is still missing right after a reload is a broken release, not an old tab. */
const RETRY_AFTER_MS = 30_000

export function reloadWhenOutdated(router: Router, open = (address: string) => window.location.assign(address)): void {
  let fileMissing = false
  window.addEventListener('vite:preloadError', () => { fileMissing = true })
  router.onError((_error, to) => {
    if (!fileMissing) return
    fileMissing = false
    if (Date.now() - Number(sessionStorage.getItem(RELOADED_AT)) < RETRY_AFTER_MS) return
    sessionStorage.setItem(RELOADED_AT, String(Date.now()))
    open(to.fullPath)
  })
}
