<script setup lang="ts">
/** Find the duplicates of one work or creator and choose which of them to merge into it. */
import { computed, onUnmounted, ref, shallowRef, watch } from 'vue'

import { creators, works } from '@/api/client'
import type { Creator, Problem, Work } from '@/api/types'
import { useRequest } from '@/api/useApi'
import CoverArt from '@/components/CoverArt.vue'
import ErrorState from '@/components/ErrorState.vue'
import LoadingState from '@/components/LoadingState.vue'
import ModalDialog from '@/components/ModalDialog.vue'
import { MEDIA_FAMILIES, MEDIA_TYPES, counted } from '@/labels'

const TYPING_PAUSE_MS = 300
const MOST_RESULTS = 20

const props = defineProps<{
  subject: 'work' | 'creator'
  /** What the duplicates are merged into. */
  target: { id: string; name: string }
  pending: boolean
  problem: Problem | undefined
}>()
const emit = defineEmits<{ merge: [duplicates: string[]]; close: [] }>()

interface Candidate {
  id: string
  name: string
  details: string
  /** Set for a work, to tell editions apart by their covers. */
  work?: Work
}

/** Its own name to begin with: that is what a duplicate is most likely called. */
const words = ref(props.target.name)
const chosen = shallowRef<Candidate[]>([])
const found = useRequest(search)
let pause: ReturnType<typeof setTimeout> | undefined

const listed = computed(() => {
  const picked = new Set(chosen.value.map(({ id }) => id))
  return [...chosen.value, ...(found.data.value ?? []).filter(({ id }) => !picked.has(id))]
})

watch(words, () => {
  clearTimeout(pause)
  pause = setTimeout(() => void found.reload(), TYPING_PAUSE_MS)
})
onUnmounted(() => clearTimeout(pause))

async function search(): Promise<Candidate[]> {
  const query = { q: words.value.trim(), limit: MOST_RESULTS }
  if (query.q === '') return []
  const candidates = props.subject === 'work'
    ? (await works(query).next()).items.map(fromWork)
    : (await creators(query).next()).items.map(fromCreator)
  return candidates.filter(({ id }) => id !== props.target.id)
}

function fromWork(work: Work): Candidate {
  const by = work.creators?.map(({ name }) => name).join(', ')
  const details = [MEDIA_TYPES[work.media_type].one, work.release_year, by, logged(work.entry_count)]
  return { id: work.id, name: work.title, details: details.filter(Boolean).join(' · '), work }
}

function fromCreator(creator: Creator): Candidate {
  const families = (creator.families ?? []).map((family) => MEDIA_FAMILIES[family])
  return { id: creator.id, name: creator.name, details: [...families, logged(creator.logged_count)].join(' · ') }
}

function logged(count = 0): string {
  return counted(count, 'entry', 'entries')
}

function toggle(candidate: Candidate): void {
  const others = chosen.value.filter(({ id }) => id !== candidate.id)
  chosen.value = others.length === chosen.value.length ? [...others, candidate] : others
}

function submit(): void {
  if (chosen.value.length && !props.pending) emit('merge', chosen.value.map(({ id }) => id))
}
</script>

<template>
  <ModalDialog :title="`Merge into “${target.name}”`" :busy="pending" @close="emit('close')">
    <p class="muted">
      Choose the same {{ subject }} listed again. Its {{ subject === 'work' ? 'entries, ratings, and credits' : 'credits and other names' }}
      move here, and you can undo this later.
    </p>
    <form class="merge" @submit.prevent="submit">
      <input v-model="words" type="search" autofocus :aria-label="`Search ${subject}s`" :disabled="pending" />
      <ErrorState v-if="found.error.value" :problem="found.error.value" retryable @retry="found.reload()" />
      <LoadingState v-else-if="found.loading.value" label="Searching…" />
      <p v-else-if="!listed.length" class="muted" role="status">No other {{ subject }} matches. Try part of its name.</p>
      <ul v-if="listed.length" class="merge__found">
        <li v-for="candidate in listed" :key="candidate.id">
          <label>
            <input
              type="checkbox"
              :checked="chosen.includes(candidate)"
              :disabled="pending"
              @change="toggle(candidate)"
            />
            <CoverArt v-if="candidate.work" :title="candidate.name" :type="candidate.work.media_type" :image="candidate.work.image" small />
            <span>
              <strong>{{ candidate.name }}</strong>
              <span class="muted">{{ candidate.details }}</span>
            </span>
          </label>
        </li>
      </ul>
      <ErrorState v-if="problem" :problem="problem" />
      <p class="actions">
        <button type="submit" :disabled="!chosen.length || pending">
          {{ pending ? 'Merging…' : chosen.length ? `Merge ${counted(chosen.length, subject)}` : 'Merge' }}
        </button>
        <button type="button" :disabled="pending" @click="emit('close')">Cancel</button>
      </p>
    </form>
  </ModalDialog>
</template>

<style scoped>
.merge {
  display: grid;
  gap: var(--space-4);
}

.merge__found {
  margin: 0;
  padding: 0;
  list-style: none;
}

.merge__found li + li {
  border-top: 1px solid var(--border);
}

.merge__found label {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  padding: var(--space-2) 0;
  cursor: pointer;
}

.merge__found label > span:last-child {
  display: grid;
  min-width: 0;
  overflow-wrap: anywhere;
}

.merge__found .cover {
  flex: none;
}
</style>
