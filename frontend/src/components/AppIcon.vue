<script setup lang="ts">
/** The icon set: 24px outlines in the text colour. Decorative, so a control still needs its words. */

const PATHS = {
  chevron: 'm6 9 6 6 6-6',
  close: 'M6 6l12 12M18 6 6 18',
  filter: 'M4 6h16M7 12h10M10 18h4',
  heart: 'M12 20s-7.5-4.6-9-9.2C2 7.6 4 5 6.8 5 9 5 11 6.2 12 8c1-1.8 3-3 5.2-3C20 5 22 7.6 21 10.8 19.5 15.4 12 20 12 20Z',
  menu: 'M4 7h16M4 12h16M4 17h16',
  more: 'M5 12h.01M12 12h.01M19 12h.01',
  paw: 'M5 9.5a1.4 1.9 0 1 0 0 3.8 1.4 1.9 0 0 0 0-3.8ZM9.4 4.2a1.4 1.9 0 1 0 0 3.8 1.4 1.9 0 0 0 0-3.8ZM14.6 4.2a1.4 1.9 0 1 0 0 3.8 1.4 1.9 0 0 0 0-3.8ZM19 9.5a1.4 1.9 0 1 0 0 3.8 1.4 1.9 0 0 0 0-3.8ZM12 13c-2.4 0-4.6 2.4-4.6 4.5 0 1.5 1.2 2 2.4 2 .9 0 1.4-.4 2.2-.4s1.3.4 2.2.4c1.2 0 2.4-.5 2.4-2 0-2.1-2.2-4.5-4.6-4.5Z',
  refresh: 'M4 12a8 8 0 0 1 14-5l2 2M20 4v5h-5M20 12a8 8 0 0 1-14 5l-2-2M4 20v-5h5',
  review: 'M5 5h14v11h-7l-4 4v-4H5ZM9 9h6M9 12h4',
  search: 'M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14ZM20 20l-4-4',
  remove: 'M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5M14 11v5',
  star: 'm12 3.5 2.6 5.4 5.9.8-4.3 4.1 1 5.9-5.2-2.8-5.2 2.8 1-5.9-4.3-4.1 5.9-.8Z',

  // One for each media type.
  film: 'M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2ZM8 4v16M16 4v16M3 9h5M3 15h5M16 9h5M16 15h5',
  tv: 'M4 7h16a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1ZM8 3l4 4 4-4',
  anime: 'm12 3 2.2 6.3L21 12l-6.8 2.7L12 21l-2.2-6.3L3 12l6.8-2.7Z',
  book: 'M7 4h12v16H7a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2ZM5 18a2 2 0 0 1 2-2h12M10 8h5',
  comic: 'M4 5h16v11h-9l-5 4v-4H4ZM9 10h6',
  manga: 'M12 6c-2-1.5-5-2-9-2v14c4 0 7 .5 9 2 2-1.5 5-2 9-2V4c-4 0-7 .5-9 2ZM12 6v14',
  album: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18ZM12 9.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5Z',
  track: 'M9 18V5l11-2v13M9 18a3 3 0 1 1-6 0 3 3 0 0 1 6 0ZM20 16a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z',
  game: 'M7 8h10a5 5 0 0 1 5 5v1a3.5 3.5 0 0 1-6.3 2H8.3A3.5 3.5 0 0 1 2 14v-1a5 5 0 0 1 5-5ZM7 11v4M5 13h4M16 12h.01M18 14h.01',
  other: 'm12 3 9 5v8l-9 5-9-5V8Z',
}

defineProps<{ name: keyof typeof PATHS; filled?: boolean }>()
</script>

<template>
  <svg
    class="icon"
    viewBox="0 0 24 24"
    :fill="filled ? 'currentColor' : 'none'"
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
