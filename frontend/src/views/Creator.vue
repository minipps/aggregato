<script setup lang="ts">
/** One creator: the works in the archive they are credited for, in the chosen role and order. */

import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { creator, mergeCreator, splitCreator, works } from '@/api/client'
import { useIdentityChanges } from '@/api/identity'
import { readonlyAccess } from '@/api/session'
import type { Role, WorkQuery } from '@/api/types'
import { usePaged, useRequest } from '@/api/useApi'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import IdentityNotice from '@/components/IdentityNotice.vue'
import LoadingState from '@/components/LoadingState.vue'
import MergeDialog from '@/components/MergeDialog.vue'
import PagedList from '@/components/PagedList.vue'
import SplitDialog from '@/components/SplitDialog.vue'
import WorkGrid from '@/components/WorkGrid.vue'
import { useAddressFilters } from '@/filters'
import { counted, sentence } from '@/labels'
import { showTitle } from '@/router/title'

const PAGE_SIZE = 60
const ORDERS: Record<string, { label: string; query: WorkQuery }> = {
  logged: { label: 'Last logged', query: { sort: 'last_logged_at' } },
  newest: { label: 'Newest first', query: { sort: 'release_year' } },
  rating: { label: 'Highest rated', query: { sort: 'score' } },
  title: { label: 'Title', query: { sort: 'title', order: 'asc' } },
}

const route = useRoute()
const id = String(route.params['id'] ?? '')

const { filters } = useAddressFilters({ role: '', sort: 'logged' }, () => void shelf.restart())
const detail = useRequest(() => creator(id))
watch(detail.data, (found) => { if (found) showTitle(found.name) })

const shelf = usePaged(() =>
  works({
    creator: id,
    ...ORDERS[filters.sort]?.query,
    ...(filters.role === '' ? {} : { role: filters.role as Role }),
    limit: PAGE_SIZE,
  }),
)

const changes = useIdentityChanges(async () => {
  await Promise.all([detail.reload(), shelf.restart()])
})
const open = ref<'merge' | 'split'>()

const roles = computed(() => Object.keys(detail.data.value?.credits_by_role ?? {}))
const credits = computed(() =>
  Object.values(detail.data.value?.credits_by_role ?? {}).flat()
    .toSorted((a, b) => a.work_title.localeCompare(b.work_title)),
)
const otherNames = computed(() => {
  const names = (detail.data.value?.aliases ?? []).map(({ name }) => name)
  return [...new Set(names)].filter((name) => name !== detail.data.value?.name)
})
const facts = computed(() => {
  const found = detail.data.value
  if (!found) return ''
  const kind = found.kind === 'unknown' ? [] : [sentence(found.kind)]
  return [...kind, `${counted(found.logged_count ?? 0, 'entry', 'entries')} logged`].join(' · ')
})

async function merge(duplicates: string[]): Promise<void> {
  const done = `Merged ${counted(duplicates.length, 'creator')} into this one.`
  if (await changes.change(() => mergeCreator(id, duplicates), done)) open.value = undefined
}

async function split(creditIds: number[], newName?: string): Promise<void> {
  const done = `Split off ${counted(creditIds.length, 'credit')}.`
  if (await changes.change(() => splitCreator(id, creditIds, newName), done)) open.value = undefined
}
</script>

<template>
  <section>
    <LoadingState v-if="detail.loading.value" label="Loading creator…" />
    <ErrorState v-else-if="detail.error.value" :problem="detail.error.value" retryable @retry="detail.reload()" />
    <template v-else-if="detail.data.value">
      <header class="page-head">
        <div class="who">
          <h1>{{ detail.data.value.name }}</h1>
          <p class="muted">{{ facts }}</p>
          <p v-if="otherNames.length" class="muted">Also known as {{ otherNames.join(', ') }}</p>
        </div>
        <p v-if="readonlyAccess === false" class="actions">
          <button type="button" @click="open = 'merge'">Merge a duplicate</button>
          <button v-if="credits.length > 1" type="button" @click="open = 'split'">Split</button>
        </p>
      </header>
      <IdentityNotice :changes="changes" />
      <MergeDialog
        v-if="open === 'merge'"
        subject="creator"
        :target="{ id, name: detail.data.value.name }"
        :pending="changes.busy.value"
        :problem="changes.problem.value"
        @merge="merge"
        @close="open = undefined"
      />
      <SplitDialog
        v-if="open === 'split'"
        :creator="detail.data.value.name"
        :credits="credits"
        :pending="changes.busy.value"
        :problem="changes.problem.value"
        @split="split"
        @close="open = undefined"
      />

      <form class="choices" @submit.prevent>
        <div v-if="roles.length > 1 || filters.role" class="field">
          <label for="creator-role">Role</label>
          <select id="creator-role" v-model="filters.role">
            <option value="">Any</option>
            <option v-for="role in roles" :key="role" :value="role">{{ sentence(role) }}</option>
          </select>
        </div>
        <div class="field">
          <label for="creator-sort">Order</label>
          <select id="creator-sort" v-model="filters.sort">
            <option v-for="({ label }, order) in ORDERS" :key="order" :value="order">{{ label }}</option>
          </select>
        </div>
      </form>
      <PagedList :page="shelf" loading="Loading works…">
        <template #default="{ items }"><WorkGrid :works="items" :besides="id" /></template>
        <template #empty><EmptyState title="No works" detail="Nothing in the archive is credited to them in this role." /></template>
      </PagedList>
    </template>
  </section>
</template>

<style scoped>
.who {
  display: grid;
  gap: var(--space-1);
}

.who p,
.actions {
  margin: 0;
}

.choices {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-3);
}
</style>
