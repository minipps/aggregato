<script setup lang="ts">
/** Every work in the archive as covers, with search, one filter for its type, and an order. */

import { computed } from 'vue'

import { works } from '@/api/client'
import type { WorkQuery } from '@/api/types'
import { usePaged } from '@/api/useApi'
import EmptyState from '@/components/EmptyState.vue'
import FilterBar from '@/components/FilterBar.vue'
import PagedList from '@/components/PagedList.vue'
import TypeSelect from '@/components/TypeSelect.vue'
import WorkGrid from '@/components/WorkGrid.vue'
import { typeQuery, useAddressFilters } from '@/filters'
import { useKeptPage } from '@/router/returning'

/** Full rows for two to six covers side by side. */
const PAGE_SIZE = 60

const ORDERS: Record<string, { label: string; query: WorkQuery }> = {
  logged: { label: 'Last logged', query: { sort: 'last_logged_at' } },
  added: { label: 'Last added', query: { sort: 'created_at' } },
  title: { label: 'Title', query: { sort: 'title' } },
  released: { label: 'Newest release', query: { sort: 'release_year' } },
  rating: { label: 'Highest rated', query: { sort: 'score' } },
}

const { filters, active, clear } = useAddressFilters(
  { q: '', type: '', sort: 'logged' },
  () => void page.restart(),
)

const page = usePaged(() =>
  works({
    ...ORDERS[filters.sort]?.query,
    ...typeQuery(filters.type),
    ...(filters.q === '' ? {} : { q: filters.q }),
    limit: PAGE_SIZE,
  }),
)
useKeptPage(page.restart)

const filtered = computed(() => active.value > 0 || filters.q !== '')
</script>

<template>
  <section>
    <header class="page-head"><h1>Library</h1></header>

    <FilterBar v-model:search="filters.q" placeholder="Search titles" :active="active" @clear="clear">
      <TypeSelect v-model="filters.type" />
      <div class="field">
        <label for="filter-sort">Order</label>
        <select id="filter-sort" v-model="filters.sort">
          <option v-for="({ label }, order) in ORDERS" :key="order" :value="order">{{ label }}</option>
        </select>
      </div>
    </FilterBar>

    <PagedList :page="page" loading="Loading the library…">
      <template #default="{ items }"><WorkGrid :works="items" /></template>
      <template #empty>
        <EmptyState v-if="filtered" title="No works match" detail="Try another type or word." />
        <EmptyState v-else title="The library is empty" detail="Works appear here after the first sync.">
          <p><RouterLink :to="{ name: 'providers' }">Set up a provider</RouterLink></p>
        </EmptyState>
      </template>
    </PagedList>
  </section>
</template>
