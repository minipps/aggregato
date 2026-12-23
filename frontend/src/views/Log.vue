<script setup lang="ts">
/**
 * The log feed: `GET /entries` with filters and cursor paging.
 *
 * Paging uses an opaque cursor. A filter change starts a new walk, because a cursor from
 * the previous query means nothing under the new one.
 */

import { reactive, ref } from 'vue'

import { entries, providers } from '@/api/client'
import type { EntryKind, EntryQuery, MediaFamily, MediaType } from '@/api/types'
import { usePaged, useRequest } from '@/api/useApi'
import EmptyState from '@/components/EmptyState.vue'
import EntryList from '@/components/EntryList.vue'
import PagedList from '@/components/PagedList.vue'
import { ENTRY_KINDS, MEDIA_FAMILIES, MEDIA_TYPES } from '@/labels'

interface Filters {
  media_family: MediaFamily | ''
  media_type: MediaType | ''
  provider: string
  kind: EntryKind | ''
  from: string
  to: string
  q: string
}

const filters = reactive<Filters>({
  media_family: '',
  media_type: '',
  provider: '',
  kind: '',
  from: '',
  to: '',
  q: '',
})

/** The filter set the current cursor walk belongs to. */
const applied = ref<EntryQuery>({})

/** `<input type="date">` yields a UTC calendar date; API bounds are inclusive date-times. */
function query(): EntryQuery {
  return {
    ...(filters.media_family === '' ? {} : { media_family: filters.media_family }),
    ...(filters.media_type === '' ? {} : { media_type: filters.media_type }),
    ...(filters.provider === '' ? {} : { provider: filters.provider }),
    ...(filters.kind === '' ? {} : { kind: filters.kind }),
    ...(filters.from === '' ? {} : { from: `${filters.from}T00:00:00Z` }),
    ...(filters.to === '' ? {} : { to: `${filters.to}T23:59:59.999999Z` }),
    ...(filters.q === '' ? {} : { q: filters.q }),
  }
}

const feed = usePaged(() => entries(applied.value))

// The provider filter offers what is actually installed. A failure here degrades the filter to a
// free-text field rather than breaking the feed.
const installed = useRequest(providers)

async function apply(): Promise<void> {
  applied.value = query()
  await feed.restart()
}
</script>

<template>
  <div class="bento">
    <form class="card card--feature span-3" @submit.prevent="apply">
      <div class="card__head">
        <span class="card__icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
            <path d="M4 6h16M7 12h10m-7 6h4" />
          </svg>
        </span>
        <h1>Log</h1>
      </div>
      <h2 class="visually-hidden">Filters</h2>

      <div class="filters">
        <div class="field">
          <label for="filter-q">Search</label>
          <input id="filter-q" v-model="filters.q" type="search" placeholder="Titles and reviews" />
        </div>

        <div class="field">
          <label for="filter-family">Media family</label>
          <select id="filter-family" v-model="filters.media_family">
            <option value="">Any</option>
            <option v-for="(label, family) in MEDIA_FAMILIES" :key="family" :value="family">{{ label }}</option>
          </select>
        </div>

        <div class="field">
          <label for="filter-type">Media type</label>
          <select id="filter-type" v-model="filters.media_type">
            <option value="">Any</option>
            <option v-for="(label, type) in MEDIA_TYPES" :key="type" :value="type">{{ label.one }}</option>
          </select>
        </div>

        <div class="field">
          <label for="filter-provider">Provider</label>
          <input
            id="filter-provider"
            v-model="filters.provider"
            list="provider-options"
            type="text"
            placeholder="Any"
          />
          <datalist id="provider-options">
            <option v-for="provider in installed.data.value ?? []" :key="provider.id" :value="provider.id">
              {{ provider.name }}
            </option>
          </datalist>
        </div>

        <div class="field">
          <label for="filter-kind">Kind</label>
          <select id="filter-kind" v-model="filters.kind">
            <option value="">Any</option>
            <option v-for="(label, kind) in ENTRY_KINDS" :key="kind" :value="kind">{{ label }}</option>
          </select>
        </div>

        <div class="field">
          <label for="filter-from">Logged from</label>
          <input id="filter-from" v-model="filters.from" type="date" />
        </div>

        <div class="field">
          <label for="filter-to">Logged to</label>
          <input id="filter-to" v-model="filters.to" type="date" />
        </div>
        <p class="muted">Date filters use UTC days.</p>

        <button type="submit">Apply filters</button>
      </div>
    </form>

    <section class="card" aria-labelledby="loaded-count">
      <p id="loaded-count" class="metric-label">Loaded</p>
      <p class="metric">{{ feed.items.value.length }}</p>
      <p class="muted">{{ feed.done.value ? 'End of the log.' : 'More to load.' }}</p>
    </section>

    <section class="card span-4" aria-labelledby="feed-heading">
      <h2 id="feed-heading" class="visually-hidden">Entries</h2>

      <PagedList :page="feed" loading="Loading entries…">
        <template #default="{ items }"><EntryList :entries="items" /></template>
        <template #empty>
          <EmptyState
            title="No entries match"
            detail="Either nothing has synced yet, or the filters exclude everything."
          />
        </template>
      </PagedList>
    </section>
  </div>
</template>
