/** Light or dark: as the device is, or as chosen in this browser. */

import { ref, watch } from 'vue'

export type Theme = '' | 'light' | 'dark'

const KEY = 'theme'

function stored(): Theme {
  try {
    const value = localStorage.getItem(KEY)
    return value === 'light' || value === 'dark' ? value : ''
  } catch {
    return ''
  }
}

/** The choice; empty to follow the device. Setting it changes the page at once and is remembered. */
export const theme = ref<Theme>(stored())

watch(theme, (chosen) => {
  if (chosen) document.documentElement.dataset['theme'] = chosen
  else delete document.documentElement.dataset['theme']
  try {
    if (chosen) localStorage.setItem(KEY, chosen)
    else localStorage.removeItem(KEY)
  } catch {
    // It still holds for this visit.
  }
}, { immediate: true, flush: 'sync' })
