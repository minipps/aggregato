<script setup lang="ts">
/** One work: when it was logged, how it was rated, who made it, and where that is known from. */

import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { deleteEntry, mergeWork, toProblem, work } from '@/api/client'
import { useIdentityChanges } from '@/api/identity'
import { providerName } from '@/api/providerNames'
import { readonlyAccess } from '@/api/session'
import type { Credit, Entry, Opinion, Problem } from '@/api/types'
import { useRequest } from '@/api/useApi'
import AppIcon from '@/components/AppIcon.vue'
import CoverArt from '@/components/CoverArt.vue'
import CreatorNames from '@/components/CreatorNames.vue'
import EmptyState from '@/components/EmptyState.vue'
import EntryList from '@/components/EntryList.vue'
import ErrorState from '@/components/ErrorState.vue'
import IdentityNotice from '@/components/IdentityNotice.vue'
import LoadingState from '@/components/LoadingState.vue'
import LoggedAt from '@/components/LoggedAt.vue'
import MergeDialog from '@/components/MergeDialog.vue'
import RatingText from '@/components/RatingText.vue'
import WorkGrid from '@/components/WorkGrid.vue'
import { CONFIDENCES, ENTRY_KINDS, MEDIA_TYPES, counted, partLabel, sentence } from '@/labels'
import { reviewText } from '@/reviews'
import { showTitle } from '@/router/title'

/** As many entries as the API lists with a work. */
const MOST_ENTRIES = 200

const route = useRoute()
const id = String(route.params['id'] ?? '')

const detail = useRequest(() => work(id))
watch(detail.data, (found) => { if (found) showTitle(found.title) })

const changes = useIdentityChanges(detail.reload)
const merging = ref(false)
const deleting = ref(false)
const deleteProblem = ref<Problem | undefined>()
const deleted = ref(false)

/** Everyone in each role once, however many providers named them. */
const roles = computed(() => {
  const found = new Map<string, Map<string, Credit>>()
  for (const credit of detail.data.value?.credits ?? []) {
    const people = found.get(credit.role) ?? new Map<string, Credit>()
    if (!people.has(credit.creator_id)) people.set(credit.creator_id, credit)
    found.set(credit.role, people)
  }
  return Array.from(found, ([role, people]) => ({ role, people: [...people.values()] }))
})
/** What was written, and ratings and likes that are not beside an entry already. */
const opinions = computed(() => {
  const beside = new Set((detail.data.value?.entries ?? []).map(judgement))
  return (detail.data.value?.opinions ?? [])
    .map((opinion) => ({ ...opinion, text: reviewText(opinion) }))
    .filter((opinion) =>
      opinion.text !== '' || ((opinion.rating || opinion.is_liked) && !beside.has(judgement(opinion))),
    )
})

function judgement({ provider_id, subject_ref, rating, is_liked }: Entry | Opinion): string {
  return [provider_id, partLabel(subject_ref), rating?.raw, Boolean(is_liked)].join('|')
}

async function merge(duplicates: string[]): Promise<void> {
  if (await changes.change(() => mergeWork(id, duplicates), `Merged ${counted(duplicates.length, 'work')} into this one.`)) {
    merging.value = false
  }
}

async function remove(entry: Entry): Promise<void> {
  if (deleting.value || readonlyAccess.value !== false) return
  const question = `Delete this entry (${ENTRY_KINDS[entry.kind]}) from ${providerName(entry.provider_id)}? Its rating and review go too `
    + 'when it is the only entry of that record. A resync will not bring it back.'
  if (!window.confirm(question)) return
  deleting.value = true
  deleteProblem.value = undefined
  try {
    await deleteEntry(entry.id)
    deleted.value = true
    await detail.reload()
  } catch (caught) {
    deleteProblem.value = toProblem(caught)
  } finally {
    deleting.value = false
  }
}
</script>

<template>
  <section>
    <LoadingState v-if="detail.loading.value" label="Loading work…" />
    <ErrorState v-else-if="detail.error.value" :problem="detail.error.value" retryable @retry="detail.reload()" />

    <template v-else-if="detail.data.value">
      <header class="hero">
        <CoverArt
          class="hero__cover"
          :title="detail.data.value.title"
          :type="detail.data.value.media_type"
          :image="detail.data.value.image"
        />
        <div class="hero__text">
          <p class="hero__kind" :style="{ '--type': `var(--type-${detail.data.value.media_type})` }">
            <AppIcon :name="detail.data.value.media_type" />
            {{ [MEDIA_TYPES[detail.data.value.media_type].one, detail.data.value.release_year].filter(Boolean).join(' · ') }}
          </p>
          <h1>{{ detail.data.value.title }}</h1>
          <p v-if="detail.data.value.original_title" class="muted">Originally {{ detail.data.value.original_title }}</p>
          <p v-if="detail.data.value.creators?.length">By <CreatorNames :creators="detail.data.value.creators" /></p>
          <p v-if="detail.data.value.parent">
            Part of
            <RouterLink :to="{ name: 'work', params: { id: detail.data.value.parent.id } }">{{ detail.data.value.parent.title }}</RouterLink>
          </p>
          <RatingText v-if="detail.data.value.rating" class="hero__rating" :rating="detail.data.value.rating" />
          <p v-if="detail.data.value.entries?.length" class="muted">
            Logged {{ counted(detail.data.value.entry_count ?? detail.data.value.entries.length, 'time') }}, last on
            <LoggedAt :at="detail.data.value.entries[0]!.logged_at" :precision="detail.data.value.entries[0]!.logged_precision" />
          </p>
          <p v-if="readonlyAccess === false" class="hero__actions">
            <button type="button" @click="merging = true">Merge a duplicate</button>
          </p>
        </div>
      </header>
      <IdentityNotice :changes="changes" />
      <MergeDialog
        v-if="merging"
        subject="work"
        :target="{ id, name: detail.data.value.title }"
        :pending="changes.busy.value"
        :problem="changes.problem.value"
        @merge="merge"
        @close="merging = false"
      />

      <div class="parts">
        <div>
          <section aria-labelledby="entries-heading">
            <h2 id="entries-heading">Log</h2>
            <EntryList
              v-if="detail.data.value.entries?.length"
              :entries="detail.data.value.entries"
              :show-work="false"
              :deletable="readonlyAccess === false"
              @delete="remove"
            />
            <EmptyState v-else title="No entries" detail="Nothing has been logged against this work." />
            <p v-if="detail.data.value.entries?.length === MOST_ENTRIES" class="muted">These are the last {{ MOST_ENTRIES }} entries.</p>
            <ErrorState v-if="deleteProblem" :problem="deleteProblem" />
            <div role="status"><p v-if="deleted" class="note">Entry deleted.</p></div>
          </section>

          <section v-if="opinions.length" aria-labelledby="opinions-heading">
            <h2 id="opinions-heading">Ratings and reviews</h2>
            <article v-for="opinion in opinions" :key="opinion.id" class="opinion">
              <h3 class="opinion__head">
                {{ providerName(opinion.provider_id) }}
                <RatingText v-if="opinion.rating" :rating="opinion.rating" />
                <span v-if="opinion.is_liked" class="opinion__liked"><AppIcon name="heart" filled /><span class="visually-hidden">Liked</span></span>
                <span class="muted">
                  {{ partLabel(opinion.subject_ref) }}
                  <LoggedAt v-if="opinion.authored_at" :at="opinion.authored_at" precision="day" />
                </span>
              </h3>
              <details v-if="opinion.contains_spoilers && opinion.text">
                <summary>Show the review, which gives the story away</summary>
                <p class="opinion__text">{{ opinion.text }}</p>
              </details>
              <p v-else-if="opinion.text" class="opinion__text">{{ opinion.text }}</p>
            </article>
          </section>
        </div>

        <section v-if="roles.length" aria-labelledby="credits-heading">
          <h2 id="credits-heading">Credits</h2>
          <dl class="credits">
            <div v-for="{ role, people } in roles" :key="role">
              <dt>{{ sentence(role) }}</dt>
              <dd v-for="person in people" :key="person.id">
                <RouterLink :to="{ name: 'creator', params: { id: person.creator_id } }">{{ person.creator_name ?? 'Unnamed' }}</RouterLink>
                <span v-if="person.credited_as && person.credited_as !== person.creator_name" class="muted"> as {{ person.credited_as }}</span>
              </dd>
            </div>
          </dl>
        </section>
      </div>

      <section v-if="detail.data.value.siblings?.length" aria-labelledby="siblings-heading">
        <h2 id="siblings-heading">Other seasons</h2>
        <WorkGrid :works="detail.data.value.siblings" />
      </section>

      <details v-if="detail.data.value.external_ids?.length || detail.data.value.credits?.length" class="origins">
        <summary>Identifiers and sources</summary>
        <div v-if="detail.data.value.external_ids?.length" class="table-scroll">
          <table>
            <caption>What this work is recognized by</caption>
            <thead>
              <tr><th scope="col">Identifier</th><th scope="col">Value</th><th scope="col">From</th><th scope="col">Linked</th></tr>
            </thead>
            <tbody>
              <tr v-for="one in detail.data.value.external_ids" :key="`${one.namespace}:${one.value}`">
                <td>{{ one.namespace }}</td>
                <td class="mono">{{ one.value }}</td>
                <td>{{ providerName(one.source) }}</td>
                <td>{{ CONFIDENCES[one.confidence] }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-if="detail.data.value.credits?.length" class="table-scroll">
          <table>
            <caption>Where its credits come from</caption>
            <thead>
              <tr><th scope="col">Creator</th><th scope="col">Role</th><th scope="col">From</th><th scope="col">Linked</th></tr>
            </thead>
            <tbody>
              <tr v-for="credit in detail.data.value.credits" :key="credit.id">
                <td>{{ credit.creator_name }}</td>
                <td>{{ credit.role_raw ?? sentence(credit.role) }}</td>
                <td>{{ providerName(credit.source) }}</td>
                <td>{{ CONFIDENCES[credit.link_confidence] }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </details>
    </template>
  </section>
</template>

<style scoped>
.hero {
  display: grid;
  grid-template-columns: 14rem minmax(0, 1fr);
  gap: var(--space-8);
  align-items: end;
  padding-block: var(--space-4) var(--space-3);
}

.hero__text {
  display: grid;
  gap: var(--space-2);
  justify-items: start;
}

.hero p {
  margin: 0;
}

.hero h1 {
  margin: 0;
  font-size: clamp(1.75rem, 1.2rem + 2.4vw, 3rem);
  overflow-wrap: anywhere;
}

.hero__kind {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  color: var(--text-label);
  font-weight: 600;
}

.hero__kind .icon {
  color: var(--type);
}

.hero__rating {
  font-size: var(--size-xl);
}

.hero .hero__actions {
  margin-top: var(--space-2);
}

.parts {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 18rem);
  gap: var(--space-8);
  align-items: start;
}

.parts > div {
  display: grid;
  gap: var(--space-8);
}

/* Nobody is credited: the log takes the whole width. */
.parts > :only-child {
  grid-column: 1 / -1;
}

.credits {
  display: grid;
  gap: var(--space-4);
  margin: 0;
}

.credits dt {
  color: var(--text-muted);
  font-size: var(--size-sm);
}

.credits dd {
  margin: 0;
  font-weight: 600;
}

.credits a {
  color: var(--text);
  text-decoration: none;
}

.credits a:hover {
  color: var(--accent);
  text-decoration: underline;
}

.credits .muted {
  font-weight: 400;
}

.opinion + .opinion {
  margin-top: var(--space-6);
}

.opinion__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-1) var(--space-3);
  margin-bottom: var(--space-2);
}

.opinion__head .muted {
  font-weight: 400;
}

.opinion__liked {
  display: flex;
  color: var(--liked);
}

.opinion__text {
  margin: 0;
  white-space: pre-line;
  overflow-wrap: anywhere;
}

.origins {
  padding-top: var(--space-4);
  border-top: 1px solid var(--border);
}

.origins .table-scroll {
  margin-top: var(--space-4);
}

@media (max-width: 56rem) {
  .parts {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 40rem) {
  .hero {
    grid-template-columns: 7.5rem minmax(0, 1fr);
    gap: var(--space-4);
    align-items: start;
  }
}
</style>
