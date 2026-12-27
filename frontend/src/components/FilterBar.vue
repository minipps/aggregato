<script setup lang="ts">
/**
 * A list's search field and filters. Everything applies as it is chosen, and typing after a pause.
 *
 * On a phone the filters wait behind a button that says how many are in use.
 */
import { onUnmounted, ref, watch } from 'vue'

import AppIcon from '@/components/AppIcon.vue'

const TYPING_PAUSE_MS = 300

const props = defineProps<{ search: string; placeholder: string; active: number }>()
const emit = defineEmits<{ 'update:search': [text: string]; clear: [] }>()

const typed = ref(props.search)
const open = ref(false)
let pause: ReturnType<typeof setTimeout> | undefined

watch(() => props.search, (text) => { typed.value = text })
onUnmounted(() => clearTimeout(pause))

function search(): void {
  clearTimeout(pause)
  if (typed.value.trim() !== props.search) emit('update:search', typed.value.trim())
}

function searchSoon(): void {
  clearTimeout(pause)
  pause = setTimeout(search, TYPING_PAUSE_MS)
}
</script>

<template>
  <form class="bar" role="search" @submit.prevent="search">
    <div class="bar__search">
      <AppIcon name="search" />
      <input v-model="typed" type="search" :placeholder="placeholder" :aria-label="placeholder" @input="searchSoon" />
    </div>
    <button type="button" class="bar__toggle" aria-controls="filters" :aria-expanded="open" @click="open = !open">
      <AppIcon name="filter" />
      Filters
      <span v-if="active" class="badge badge--accent">{{ active }}<span class="visually-hidden"> in use</span></span>
    </button>
    <div id="filters" :class="['bar__fields', { 'bar__fields--open': open }]">
      <slot />
      <button v-if="active || search.length" type="button" class="bar__clear" @click="emit('clear')">Clear</button>
    </div>
  </form>
</template>

<style scoped>
.bar {
  display: flex;
  flex-wrap: wrap;
  align-items: end;
  gap: var(--space-3);
}

.bar__search {
  position: relative;
  flex: 1 1 16rem;
  max-width: 26rem;
}

.bar__search .icon {
  position: absolute;
  top: 50%;
  left: var(--space-4);
  color: var(--text-muted);
  transform: translateY(-50%);
  pointer-events: none;
}

.bar__search input {
  width: 100%;
  padding-left: 2.85rem;
}

.bar__toggle {
  display: none;
}

.bar__fields {
  display: flex;
  flex-wrap: wrap;
  align-items: end;
  gap: var(--space-3);
}

.bar__clear {
  min-height: 2.75rem;
  background: none;
  color: var(--accent);
}

@media (max-width: 48rem) {
  .bar__search {
    flex-basis: 10rem;
    max-width: none;
  }

  .bar__toggle {
    display: flex;
    align-items: center;
    gap: var(--space-2);
    min-height: 2.75rem;
  }

  .bar__fields {
    display: none;
    width: 100%;
  }

  .bar__fields--open {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
