/** Notice when the reader turns to something else, to close what is open. */

import { onMounted, onUnmounted, type Ref } from 'vue'

/** Call `left` whenever anything outside `element` is pressed or focused. */
export function useOutside(element: Readonly<Ref<HTMLElement | null>>, left: () => void): void {
  function look(event: Event): void {
    if (!element.value?.contains(event.target as Node)) left()
  }

  onMounted(() => {
    document.addEventListener('pointerdown', look)
    document.addEventListener('focusin', look)
  })
  onUnmounted(() => {
    document.removeEventListener('pointerdown', look)
    document.removeEventListener('focusin', look)
  })
}
