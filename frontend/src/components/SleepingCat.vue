<script setup lang="ts">
/** The resident cat, curled up asleep. Decorative, and only on a page that has nothing else to show. */
</script>

<template>
  <svg class="cat" viewBox="0 0 222 124" aria-hidden="true">
    <path class="cat__body" d="M20 108C8 58 58 22 112 24C166 26 202 58 204 96C205 112 196 119 184 119H34C26 119 22 115 20 108Z" />
    <path d="M24 86C23 77 25 70 28 65L30 44Q31 38 36 41L48 52C55 50 63 50 70 52L82 41Q87 38 88 44L90 65C93 70 95 77 94 86C93 102 78 109 59 109C40 109 25 102 24 86Z" />
    <path class="cat__ears" d="M36 50L37 58M82 50L81 58" />
    <path class="cat__face" d="M37 85q6 6 12 0M69 85q6 6 12 0M54 92q2.5 4 5 0q2.5 4 5 0" />
    <path class="cat__cheeks" d="M29 94a5 3 0 1 0 10 0a5 3 0 1 0-10 0ZM79 94a5 3 0 1 0 10 0a5 3 0 1 0-10 0Z" />
    <path d="M204 96C205 112 196 119 184 119H113A7.5 7.5 0 0 1 113 104H160C176 104 184 98 186 84" />
  </svg>
</template>

<style scoped>
.cat {
  display: block;
  width: 9rem;
  fill: var(--surface);
  stroke: var(--cat);
  stroke-width: 3;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.cat__body {
  transform-origin: 50% 100%;
  animation: breathe 5s ease-in-out infinite;
}

.cat__ears {
  stroke: var(--cat-pink);
  stroke-width: 4;
}

.cat__face {
  fill: none;
  stroke-width: 2.6;
}

.cat__cheeks {
  fill: var(--cat-pink);
  stroke: none;
  opacity: 0.5;
}

@keyframes breathe {
  50% {
    transform: scaleY(1.025);
  }
}
</style>
