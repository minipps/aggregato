<script setup lang="ts">
/** The icon set: 24px outlines in the text colour. Decorative, so a control still needs its words. */

const PATHS = {
  chevron: 'm6 9 6 6 6-6',
  close: 'M6 6l12 12M18 6 6 18',
  menu: 'M4 7h16M4 12h16M4 17h16',
}

defineProps<{ name: keyof typeof PATHS }>()
</script>

<template>
  <svg
    class="icon"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    stroke-width="2"
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
  >
    <path :d="PATHS[name]" />
  </svg>
</template>

<style scoped>
.icon {
  flex: none;
  width: 1.25em;
  height: 1.25em;
}
</style>
