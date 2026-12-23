<script setup lang="ts">
/** What was just merged or split on this page, with its undo. */
import type { IdentityChanges } from '@/api/identity'
import ErrorState from '@/components/ErrorState.vue'

defineProps<{ changes: IdentityChanges }>()
</script>

<template>
  <ErrorState v-if="changes.problem.value" :problem="changes.problem.value" />
  <div role="status">
    <p v-if="changes.notice.value" class="note done">
      {{ changes.notice.value }}
      <button v-if="changes.undoable.value" type="button" :disabled="changes.busy.value" @click="changes.undo()">Undo</button>
    </p>
  </div>
</template>

<style scoped>
.done {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2) var(--space-4);
  max-width: none;
  margin: 0;
}
</style>
