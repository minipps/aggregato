/** Filters kept in the address, so a filtered list can be reloaded, bookmarked, and returned to. */

import { computed, reactive, watch, type ComputedRef } from 'vue'
import { useRoute, useRouter, type LocationQuery } from 'vue-router'

import type { MediaFamily, MediaType } from '@/api/types'
import { MEDIA_TYPES } from '@/labels'

export interface AddressFilters<T> {
  /** Bind controls to these. A change is written to the address and reported once. */
  filters: T
  /** How many differ from their defaults, the search text and the order not counted. */
  active: ComputedRef<number>
  clear: () => void
}

/**
 * Follow the address of the page this is called on.
 *
 * `defaults` names the filters. One at its default is left out of the address. `changed` runs once
 * for every change, whether a control or the address caused it.
 */
export function useAddressFilters<T extends Record<string, string>>(
  defaults: T,
  changed: () => void,
): AddressFilters<T> {
  const route = useRoute()
  const router = useRouter()
  const page = route.name
  const names: (keyof T & string)[] = Object.keys(defaults)

  function read(query: LocationQuery): T {
    return Object.fromEntries(
      names.map((name) => [name, typeof query[name] === 'string' ? query[name] : defaults[name]]),
    ) as T
  }

  const filters = reactive(read(route.query)) as T

  watch(() => route.query, (query) => {
    // The page may be kept while another one is open, whose address is not about these filters.
    if (route.name === page) Object.assign(filters, read(query))
  })
  watch(() => ({ ...filters }), (now, before) => {
    if (names.every((name) => now[name] === before[name])) return
    const query = Object.fromEntries(
      names.filter((name) => now[name] !== defaults[name]).map((name) => [name, now[name]]),
    )
    void router.replace({ query })
    changed()
  })

  return {
    filters,
    active: computed(() =>
      names.filter((name) => name !== 'q' && name !== 'sort' && filters[name] !== defaults[name]).length,
    ),
    clear: () => Object.assign(filters, { ...defaults, sort: filters.sort }),
  }
}

/** The API's parameters for one choice that is either a media type or a whole family. */
export function typeQuery(type: string): { media_type?: MediaType; media_family?: MediaFamily } {
  if (type === '') return {}
  return type in MEDIA_TYPES ? { media_type: type as MediaType } : { media_family: type as MediaFamily }
}
