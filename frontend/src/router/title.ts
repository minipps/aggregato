const SITE = 'Aggregato'

/** Name the browser tab after the current page. */
export function showTitle(title?: string): void {
  document.title = title ? `${title} · ${SITE}` : SITE
}
