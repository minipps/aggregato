<script setup lang="ts">
/** The log: every entry, newest first and by day unless another order is chosen. */

import { computed } from 'vue'

import { entries, providers } from '@/api/client'
import type { EntryKind, EntryQuery } from '@/api/types'
import { usePaged, useRequest } from '@/api/useApi'
import EmptyState from '@/components/EmptyState.vue'
import EntryList from '@/components/EntryList.vue'
import FilterBar from '@/components/FilterBar.vue'
import PagedList from '@/components/PagedList.vue'
import PartsSelect from '@/components/PartsSelect.vue'
import TypeSelect from '@/components/TypeSelect.vue'
import { dayBounds } from '@/dates'
import { typeQuery, useAddressFilters } from '@/filters'
import { ENTRY_KINDS } from '@/labels'
import { useKeptPage } from '@/router/returning'

const ORDERS: Record<string, { label: string; query: EntryQuery }> = {
  newest: { label: 'Newest first', query: {} },
  oldest: { label: 'Oldest first', query: { order: 'asc' } },
  // Entries without a rating have no place in this order.
  rating: { label: 'Highest rated', query: { sort: 'score', score_min: 0 } },
  added: { label: 'Last added', query: { sort: 'ingested_at' } },
}

const { filters, active, clear } = useAddressFilters(
  { q: '', type: '', provider: '', kind: '', parts: '', from: '', to: '', sort: 'newest' },
  () => void feed.restart(),
)

function query(): EntryQuery {
  return {
    ...ORDERS[filters.sort]?.query,
    ...typeQuery(filters.type),
    ...(filters.provider === '' ? {} : { provider: filters.provider }),
    ...(filters.kind === '' ? {} : { kind: filters.kind as EntryKind }),
    ...(filters.parts === '' ? {} : { include_subunits: true }),
    ...dayBounds(filters.from, filters.to),
    ...(filters.q === '' ? {} : { q: filters.q }),
  }
}

const feed = usePaged(() => entries(query()))
useKeptPage(feed.restart)

/** Only what can have entries: a provider in use, one used before, or the one in the address. */
const installed = useRequest(providers)
const offered = computed(() =>
  (installed.data.value ?? []).filter(
    ({ id, enabled, last_success_at }) => enabled || last_success_at || id === filters.provider,
  ),
)
const filtered = computed(() => active.value > 0 || filters.q !== '')
const byDay = computed(() => filters.sort === 'newest' || filters.sort === 'oldest')
</script>

<template>
  <section>
    <header class="page-head"><h1>Log</h1></header>

    <FilterBar v-model:search="filters.q" placeholder="Search titles and reviews" :active="active" @clear="clear">
      <TypeSelect v-model="filters.type" />
      <div class="field">
        <label for="filter-provider">Provider</label>
        <select id="filter-provider" v-model="filters.provider">
          <option value="">Any</option>
          <option v-for="provider in offered" :key="provider.id" :value="provider.id">{{ provider.name }}</option>
        </select>
      </div>
      <div class="field">
        <label for="filter-kind">Activity</label>
        <select id="filter-kind" v-model="filters.kind">
          <option value="">Any</option>
          <option v-for="(label, kind) in ENTRY_KINDS" :key="kind" :value="kind">{{ label }}</option>
        </select>
      </div>
      <PartsSelect v-model="filters.parts" />
      <div class="field">
        <label for="filter-from">From</label>
        <input id="filter-from" v-model.lazy="filters.from" type="date" :max="filters.to" />
      </div>
      <div class="field">
        <label for="filter-to">To</label>
        <input id="filter-to" v-model.lazy="filters.to" type="date" :min="filters.from" />
      </div>
      <div class="field">
        <label for="filter-sort">Order</label>
        <select id="filter-sort" v-model="filters.sort">
          <option v-for="({ label }, order) in ORDERS" :key="order" :value="order">{{ label }}</option>
        </select>
      </div>
    </FilterBar>
    <p v-if="filters.from || filters.to" class="muted">Date filters use UTC days.</p>

    <PagedList :page="feed" loading="Loading entries…">
      <template #default="{ items }"><EntryList :entries="items" :by-day="byDay" /></template>
      <template #empty>
        <EmptyState v-if="filtered" title="No entries match" detail="Try fewer filters or another word." />
        <EmptyState v-else title="Nothing logged yet" detail="Entries appear here after the first sync.">
          <p><RouterLink :to="{ name: 'providers' }">Set up a provider</RouterLink></p>
        </EmptyState>
      </template>
    </PagedList>
  </section>
</template>
