<script setup lang="ts" generic="T">
/**
 * One cursor-paged list with its loading, error, empty, and "load more" states.
 *
 * Items stay on screen while more are fetched, and while a changed filter is applied.
 */
import type { PagedRequest } from '@/api/useApi'
import ErrorState from '@/components/ErrorState.vue'
import LoadingState from '@/components/LoadingState.vue'

defineProps<{ page: PagedRequest<T>; loading: string }>()
defineSlots<{ default(props: { items: T[] }): unknown; empty(): unknown }>()
</script>

<template>
  <div class="paged" :aria-busy="page.loading.value">
    <slot v-if="page.items.value.length" :items="page.items.value" />
    <ErrorState v-if="page.error.value" :problem="page.error.value" retryable @retry="page.loadMore()" />
    <LoadingState v-else-if="page.loading.value && !page.items.value.length" :label="loading" />
    <slot v-else-if="!page.items.value.length" name="empty" />
    <p v-else-if="!page.done.value" class="actions">
      <button type="button" :disabled="page.loading.value" @click="page.loadMore()">
        {{ page.loading.value ? 'Loading…' : 'Load more' }}
      </button>
    </p>
  </div>
</template>

<style scoped>
.paged {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: var(--gap);
}
</style>
