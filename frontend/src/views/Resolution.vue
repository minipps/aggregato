<script setup lang="ts">
/** Works and creators that may be one and the same, for the reader to decide. */
import { nextTick, onMounted, onUnmounted, ref, useTemplateRef } from 'vue'

import { refreshAttention } from '@/api/attention'
import { decideResolution, resolutionQueue, toProblem, undoMerge } from '@/api/client'
import { providerName } from '@/api/providerNames'
import { readonlyAccess } from '@/api/session'
import type { Problem, ResolutionItem } from '@/api/types'
import { usePaged } from '@/api/useApi'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import MatchSide from '@/components/MatchSide.vue'
import MergeHistory from '@/components/MergeHistory.vue'
import PagedList from '@/components/PagedList.vue'
import { MEDIA_TYPES } from '@/labels'

const queue = usePaged(() => resolutionQueue())
const active = ref(0)
const notice = ref('')
const undoId = ref<number | undefined>()
const busy = ref(false)
const failure = ref<Problem | undefined>()
const history = useTemplateRef('history')
const cards = useTemplateRef<HTMLElement[]>('cards')
const CANDIDATE_KEY = /^[1-9]$/

function thing(item: ResolutionItem): string {
  if (item.subject === 'creator') return 'creator'
  const type = item.proposed.media_type ?? 'other'
  if (type === 'other') return 'work'
  return type === 'tv' ? 'TV series' : MEDIA_TYPES[type].one.toLowerCase()
}

/** Run one change at a time, so a key pressed twice cannot answer the next item by accident. */
async function change(action: () => Promise<void>): Promise<void> {
  if (busy.value || readonlyAccess.value !== false) return
  busy.value = true
  failure.value = undefined
  try {
    await action()
    void refreshAttention()
  } catch (caught) {
    failure.value = toProblem(caught)
  } finally {
    busy.value = false
  }
}

function decide(item: ResolutionItem, decision: 'linked' | 'created', targetId?: string): Promise<void> {
  return change(async () => {
    const log = await decideResolution(item.id, decision, targetId)
    const hadFocus = cards.value?.some((card) => card.contains(document.activeElement))
    queue.items.value = queue.items.value.filter((waiting) => waiting.id !== item.id)
    active.value = Math.min(active.value, Math.max(0, queue.items.value.length - 1))
    undoId.value = log.id
    notice.value = decision === 'linked' ? 'Merged into one.' : 'Kept apart.'
    void history.value?.reload()
    if (hadFocus) await focusActive()
  })
}

function undo(): Promise<void> {
  return change(async () => {
    if (undoId.value === undefined) return
    await undoMerge(undoId.value)
    void history.value?.reload()
    reopened()
  })
}

/** Show the question again after an undo, from here or from the history. */
function reopened(): void {
  undoId.value = undefined
  notice.value = 'Undone.'
  active.value = 0
  void queue.restart()
}

async function focusActive(): Promise<void> {
  await nextTick()
  cards.value?.[active.value]?.focus()
}

function keys(event: KeyboardEvent): void {
  // Copying a title with Ctrl+C is not an answer.
  if (event.ctrlKey || event.metaKey || event.altKey) return
  if (event.target instanceof Element && event.target.closest('input, textarea, select')) return
  const item = queue.items.value[active.value]
  if (!item) return
  const step = { ArrowDown: 1, j: 1, ArrowUp: -1, k: -1 }[event.key]
  if (step !== undefined) {
    event.preventDefault()
    active.value = Math.max(0, Math.min(active.value + step, queue.items.value.length - 1))
    void focusActive()
  }
  if (event.key === 'c') void decide(item, 'created')
  const candidate = CANDIDATE_KEY.test(event.key) ? item.candidates[Number(event.key) - 1] : undefined
  if (candidate) void decide(item, 'linked', candidate.id)
}
onMounted(() => window.addEventListener('keydown', keys))
onUnmounted(() => window.removeEventListener('keydown', keys))
</script>

<template>
  <section>
    <header class="page-head">
      <h1>Matches to review</h1>
      <p class="decided" role="status">
        {{ notice }}
        <button v-if="readonlyAccess === false && undoId !== undefined" type="button" :disabled="busy" @click="undo">Undo</button>
      </p>
    </header>
    <ErrorState v-if="failure" :problem="failure" />

    <PagedList :page="queue" loading="Loading matches…">
      <template #default="{ items }">
        <ol class="queue">
          <li
            v-for="(item, index) in items"
            :key="item.id"
            ref="cards"
            :class="['card', { 'queue__active': index === active }]"
            tabindex="-1"
            @focusin="active = index"
          >
            <h2>Is this the same {{ thing(item) }}?</h2>
            <div>
              <p class="queue__from">New from {{ providerName(item.provider_id) }}</p>
              <MatchSide :side="item.proposed" />
            </div>
            <div>
              <p class="queue__from">Already in your archive</p>
              <ol class="rows">
                <li v-for="(candidate, place) in item.candidates" :key="candidate.id" class="queue__candidate">
                  <MatchSide :side="candidate" />
                  <button v-if="readonlyAccess === false" type="button" :disabled="busy" :aria-label="`Same as ${candidate.label}, ${place + 1}`" @click="decide(item, 'linked', candidate.id)">Same</button>
                </li>
              </ol>
              <p v-if="!item.candidates.length" class="muted">What it was compared with is gone.</p>
            </div>
            <p v-if="readonlyAccess === false" class="actions">
              <button type="button" :disabled="busy" @click="decide(item, 'created')">
                {{ item.candidates.length > 1 ? 'None of these' : 'Not the same' }}
              </button>
            </p>
          </li>
        </ol>
        <p v-if="readonlyAccess === false" class="queue__keys muted">
          <kbd>j</kbd> <kbd>k</kbd> next and previous · <kbd>1</kbd>–<kbd>9</kbd> the same as that one · <kbd>c</kbd> keep apart
        </p>
      </template>
      <template #empty>
        <EmptyState title="Nothing to review" detail="Questions come up when two providers may mean the same work or creator." />
      </template>
    </PagedList>

    <MergeHistory ref="history" @undone="reopened" />
  </section>
</template>

<style scoped>
.decided {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  margin: 0;
}

.queue {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 26rem), 1fr));
  align-items: start;
  gap: var(--gap);
  margin: 0;
  padding: 0;
  list-style: none;
}

.queue__active {
  box-shadow: 0 0 0 2px var(--accent);
}

.queue__from {
  margin-bottom: var(--space-2);
  color: var(--text-muted);
  font-size: var(--size-sm);
}

.queue__candidate {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding-block: var(--space-2);
}

.queue h2 {
  color: var(--text);
}

kbd {
  padding: 0.1rem 0.4rem;
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-sm);
  font: inherit;
  font-size: var(--size-sm);
}

@media (hover: none) {
  .queue__keys {
    display: none;
  }
}
</style>
