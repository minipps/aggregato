<script setup lang="ts">
/** A few counts as columns, each labelled with its value and leading to the entries behind it. */
import { computed } from 'vue'
import type { RouteLocationRaw } from 'vue-router'

export interface Column {
  key: string
  /** Under the column. */
  label: string
  /** The whole name, for a screen reader and the tooltip. */
  name: string
  count: number
  to: RouteLocationRaw
}

const props = defineProps<{ columns: Column[]; title: string }>()

const highest = computed(() => Math.max(1, ...props.columns.map(({ count }) => count)))
</script>

<template>
  <ul class="columns" :aria-label="title">
    <li v-for="column in columns" :key="column.key">
      <RouterLink :to="column.to" :title="`${column.name}: ${column.count}`" :aria-label="`${column.name}: ${column.count}`">
        <span class="columns__plot">
          <span class="columns__count">{{ column.count }}</span>
          <span class="columns__bar" :style="{ height: `${(column.count / highest) * 100}%` }" />
        </span>
        <span class="columns__label">{{ column.label }}</span>
      </RouterLink>
    </li>
  </ul>
</template>

<style scoped>
.columns {
  display: flex;
  margin: 0;
  padding: 0;
  list-style: none;
}

.columns li {
  flex: 1;
  min-width: 0;
}

.columns a {
  display: grid;
  gap: var(--space-1);
  border-radius: var(--radius-sm);
  color: var(--text-muted);
  font-size: var(--size-sm);
  text-align: center;
  text-decoration: none;
}

/* The column's own share of the height, with room above the highest for its number. */
.columns__plot {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: flex-end;
  height: 7rem;
  padding-top: 1.4rem;
  border-bottom: 1px solid var(--border-strong);
}

.columns__count {
  flex: none;
  margin-top: -1.4rem;
  color: var(--text);
  font-variant-numeric: tabular-nums;
  line-height: 1.4rem;
}

.columns__bar {
  flex: none;
  width: min(1.75rem, 70%);
  border-radius: var(--radius-sm) var(--radius-sm) 0 0;
  background: var(--accent);
  transition: filter var(--fast) ease-out;
}

.columns a:hover .columns__bar {
  filter: brightness(1.2);
}

.columns a:hover .columns__label {
  color: var(--text);
}
</style>
