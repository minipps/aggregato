<script setup lang="ts">
/** Everyone credited on something in the archive, the most logged first. */

import { computed } from 'vue'

import { creators } from '@/api/client'
import type { CreatorQuery } from '@/api/types'
import { usePaged } from '@/api/useApi'
import EmptyState from '@/components/EmptyState.vue'
import FilterBar from '@/components/FilterBar.vue'
import PagedList from '@/components/PagedList.vue'
import TypeSelect from '@/components/TypeSelect.vue'
import { typeQuery, useAddressFilters } from '@/filters'
import { counted, MEDIA_FAMILIES } from '@/labels'
import { useKeptPage } from '@/router/returning'

const PAGE_SIZE = 60

const ORDERS: Record<string, { label: string; query: CreatorQuery }> = {
  logged: { label: 'Most logged', query: { sort: 'logged_count' } },
  name: { label: 'Name', query: { sort: 'name' } },
  added: { label: 'Last added', query: { sort: 'created_at' } },
}

const { filters, active, clear } = useAddressFilters(
  { q: '', type: '', sort: 'logged' },
  () => void page.restart(),
)

const page = usePaged(() =>
  creators({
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
    <header class="page-head"><h1>Creators</h1></header>

    <FilterBar v-model:search="filters.q" placeholder="Search names" :active="active" @clear="clear">
      <TypeSelect v-model="filters.type" />
      <div class="field">
        <label for="filter-sort">Order</label>
        <select id="filter-sort" v-model="filters.sort">
          <option v-for="({ label }, order) in ORDERS" :key="order" :value="order">{{ label }}</option>
        </select>
      </div>
    </FilterBar>

    <PagedList :page="page" loading="Loading creators…">
      <template #default="{ items }">
        <ul class="creators">
          <li v-for="creator in items" :key="creator.id">
            <RouterLink class="creator" :to="{ name: 'creator', params: { id: creator.id } }">
              <span class="creator__mark" aria-hidden="true">{{ creator.name.charAt(0) }}</span>
              <span class="creator__name">{{ creator.name }}</span>
              <span class="creator__meta">
                {{ counted(creator.logged_count ?? 0, 'entry', 'entries') }}<template v-if="creator.families?.length"> · {{ creator.families.map((family) => MEDIA_FAMILIES[family]).join(', ') }}</template>
              </span>
            </RouterLink>
          </li>
        </ul>
      </template>
      <template #empty>
        <EmptyState v-if="filtered" title="No creators match" detail="Try another type or name." />
        <EmptyState v-else title="No creators yet" detail="They appear when a provider supplies credits." />
      </template>
    </PagedList>
  </section>
</template>

<style scoped>
.creators {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(17rem, 1fr));
  gap: var(--space-1) var(--gap);
  /* The rows' hover wash reaches past the page edge, so that their content lines up with it. */
  margin: 0 calc(-1 * var(--space-2));
  padding: 0;
  list-style: none;
}

.creator {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  column-gap: var(--space-3);
  align-items: center;
  padding: var(--space-2);
  border-radius: var(--radius-pill);
  color: var(--text);
  text-decoration: none;
}

.creator:hover {
  background: var(--surface);
}

.creator__mark {
  display: grid;
  grid-row: span 2;
  place-items: center;
  width: 2.75rem;
  height: 2.75rem;
  border-radius: 50%;
  background: var(--accent-soft);
  color: var(--accent);
  font-family: var(--font-round);
  font-size: var(--size-lg);
  font-weight: 700;
  text-transform: uppercase;
}

.creator__name {
  overflow: hidden;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.creator__meta {
  color: var(--text-muted);
  font-size: var(--size-sm);
}
</style>
