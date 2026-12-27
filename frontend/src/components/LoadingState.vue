<script setup lang="ts">
/** Shared loading state for API-backed views. */
import AppIcon from './AppIcon.vue'

const props = withDefaults(defineProps<{ label?: string }>(), { label: 'Loading…' })
</script>

<template>
  <!-- Polite live region: a screen reader hears that work is in progress without losing its place. -->
  <p class="state" role="status" aria-live="polite">
    <span class="state__trail" aria-hidden="true"><AppIcon v-for="step in 3" :key="step" name="paw" filled /></span>
    {{ props.label }}
  </p>
</template>

<style scoped>
.state {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  color: var(--text-muted);
  padding: var(--space-4) 0;
}

/* Prints of a cat walking by, left and right paw in turn. */
.state__trail {
  display: flex;
  gap: var(--space-1);
  color: var(--cat);
}

.state__trail .icon {
  width: 0.9rem;
  height: 0.9rem;
  rotate: 80deg;
  translate: 0 0.2rem;
  animation: step 1.8s ease-out infinite;
}

.state__trail .icon:nth-child(2) {
  translate: 0 -0.2rem;
  animation-delay: 0.3s;
}

.state__trail .icon:nth-child(3) {
  animation-delay: 0.6s;
}

@keyframes step {
  0% {
    opacity: 0.2;
  }

  20%,
  50% {
    opacity: 1;
  }

  100% {
    opacity: 0.2;
  }
}
</style>
