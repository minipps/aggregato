<script setup lang="ts">
/** Counts in the order given, each with a bar for its size next to the largest. */
import { computed } from 'vue'
import type { RouteLocationRaw } from 'vue-router'

import type { MediaType } from '@/api/types'
import AppIcon from '@/components/AppIcon.vue'
import CoverArt from '@/components/CoverArt.vue'

export interface RankedItem {
  key: string
  label: string
  count: number
  to?: RouteLocationRaw
  /** Shown as artwork with `covers`, and as an icon otherwise. */
  type?: MediaType | null | undefined
  image?: string | null | undefined
}

const props = defineProps<{ items: RankedItem[]; covers?: boolean }>()

const highest = computed(() => Math.max(1, ...props.items.map(({ count }) => count)))
</script>

<template>
  <ol class="ranked">
    <li v-for="item in items" :key="item.key">
      <CoverArt v-if="covers" :title="item.label" :type="item.type ?? 'other'" :image="item.image" small />
      <AppIcon v-else-if="item.type" class="ranked__icon" :name="item.type" :style="{ color: `var(--type-${item.type})` }" />
      <div>
        <p>
          <RouterLink v-if="item.to" :to="item.to">{{ item.label }}</RouterLink>
          <span v-else>{{ item.label }}</span>
          <span class="ranked__count">{{ item.count.toLocaleString() }}</span>
        </p>
        <span class="ranked__bar" :style="{ width: `${(item.count / highest) * 100}%` }" />
      </div>
    </li>
  </ol>
</template>

<style scoped>
.ranked {
  display: grid;
  gap: var(--space-3);
  margin: 0;
  padding: 0;
  list-style: none;
}

.ranked li {
  display: flex;
  align-items: center;
  gap: var(--space-3);
}

.ranked li > div {
  flex: 1;
  min-width: 0;
}

.ranked p {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--space-3);
  max-width: none;
  font-weight: 600;
  overflow-wrap: anywhere;
}

.ranked__count {
  color: var(--text-muted);
  font-variant-numeric: tabular-nums;
}

.ranked__bar {
  display: block;
  height: 0.4rem;
  margin-top: var(--space-1);
  border-radius: var(--radius-pill);
  background: var(--accent);
}
</style>
