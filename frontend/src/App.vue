<script setup lang="ts">
import { KeepAlive, computed, nextTick, onMounted, onUnmounted, useTemplateRef, watch } from 'vue'
import { RouterView, useRoute, useRouter } from 'vue-router'

import { refreshAttention } from '@/api/attention'
import { loadProviderNames } from '@/api/providerNames'
import { loadSession, sessionInfo } from '@/api/session'
import SiteHeader from '@/components/SiteHeader.vue'
import { KEPT_PAGES } from '@/router/returning'

const router = useRouter()
const route = useRoute()
const main = useTemplateRef('main')

// Signing out drops the kept pages, so that going back cannot show them.
const kept = computed(() => (route.name === 'login' ? [] : KEPT_PAGES))

// What this browser's credential allows decides whether any write control is rendered at all. Views
// read the flag; nothing else has to thread it through.
onMounted(() => void loadSession())
watch(sessionInfo, (current) => {
  void refreshAttention()
  if (current) void loadProviderNames()
})

const stopFollowing = router.afterEach((to, from, failure) => {
  if (failure || to.path === from.path || from.matched.length === 0) return
  void refreshAttention()
  // A new page starts at its top for the keyboard and a screen reader too, not at the old link.
  void nextTick(() => main.value?.focus({ preventScroll: true }))
})

function onReturn(): void {
  if (document.visibilityState === 'visible') void refreshAttention()
}
onMounted(() => document.addEventListener('visibilitychange', onReturn))
onUnmounted(() => {
  stopFollowing()
  document.removeEventListener('visibilitychange', onReturn)
})
</script>

<template>
  <a class="skip-link" href="#main-content">Skip to content</a>
  <SiteHeader />
  <main id="main-content" ref="main" tabindex="-1">
    <!-- Keyed by address: one work's half-typed merge or notice must not carry over to the next. -->
    <RouterView v-slot="{ Component, route: { path } }">
      <KeepAlive :include="kept"><component :is="Component" :key="path" /></KeepAlive>
    </RouterView>
  </main>
</template>
