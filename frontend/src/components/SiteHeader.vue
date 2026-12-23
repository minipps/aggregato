<script setup lang="ts">
/**
 * Site navigation: the archive's own pages up front, everything about running it under Manage.
 *
 * On a phone both live behind one Menu button.
 */
import { computed, onMounted, onUnmounted, ref, useTemplateRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { attention, attentionTotal } from '@/api/attention'
import { readonlyAccess, sessionInfo, signOut } from '@/api/session'
import AppIcon from '@/components/AppIcon.vue'

const PAGES = [
  { name: 'dashboard', label: 'Home' },
  { name: 'log', label: 'Log' },
  { name: 'library', label: 'Library' },
  { name: 'creators', label: 'Creators' },
  { name: 'stats', label: 'Stats' },
]
const MOST_SHOWN = 99

const route = useRoute()
const router = useRouter()
const header = useTemplateRef('header')
const menuButton = useTemplateRef('menuButton')
const manageButton = useTemplateRef('manageButton')
const menuOpen = ref(false)
const manageOpen = ref(false)
const signingOut = ref(false)
const signOutFailed = ref(false)

const managePages = computed(() => [
  { name: 'providers', label: 'Providers', waiting: attention.value?.providers },
  { name: 'sync-history', label: 'Sync history' },
  // What a read-only credential could not open is not offered to it.
  ...(readonlyAccess.value === false
    ? [
        { name: 'ingest-failures', label: 'Failed records', waiting: attention.value?.ingest_failures },
        { name: 'resolution', label: 'Matches to review', waiting: attention.value?.resolutions },
      ]
    : []),
  { name: 'settings', label: 'Settings' },
])
const managing = computed(() => managePages.value.some((page) => page.name === route.name))

function shown(count: number): string {
  return count > MOST_SHOWN ? `${MOST_SHOWN}+` : String(count)
}

function close(): void {
  menuOpen.value = false
  manageOpen.value = false
}

/** Escape closes whatever is open and puts the focus back where it was opened. */
function dismiss(): void {
  const opener = manageOpen.value ? manageButton.value : menuOpen.value ? menuButton.value : null
  close()
  opener?.focus()
}

function closeFromOutside(event: Event): void {
  if (!header.value?.contains(event.target as Node)) close()
}

async function leave(): Promise<void> {
  signingOut.value = true
  signOutFailed.value = false
  try {
    await signOut()
    await router.push({ name: 'login' })
  } catch {
    signOutFailed.value = true
  } finally {
    signingOut.value = false
  }
}

watch(() => route.path, close)
onMounted(() => {
  document.addEventListener('pointerdown', closeFromOutside)
  document.addEventListener('focusin', closeFromOutside)
})
onUnmounted(() => {
  document.removeEventListener('pointerdown', closeFromOutside)
  document.removeEventListener('focusin', closeFromOutside)
})
</script>

<template>
  <header ref="header" class="site-header" @keydown.esc="dismiss">
    <nav aria-label="Main">
      <RouterLink class="brand" :to="{ name: 'dashboard' }">
        <!-- The mark is the layout itself: four tiles of a grid, one of them wide. -->
        <svg viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
          <rect x="1" y="1" width="11" height="7" rx="2" />
          <rect x="14" y="1" width="5" height="7" rx="2" opacity="0.55" />
          <rect x="1" y="10" width="5" height="9" rx="2" opacity="0.55" />
          <rect x="8" y="10" width="11" height="9" rx="2" />
        </svg>
        Aggregato
      </RouterLink>
      <p v-if="readonlyAccess" class="badge badge--warn">Read-only</p>

      <template v-if="route.name !== 'login'">
        <button
          ref="menuButton"
          type="button"
          class="menu-button"
          aria-controls="site-menu"
          :aria-expanded="menuOpen"
          @click="menuOpen = !menuOpen"
        >
          <AppIcon :name="menuOpen ? 'close' : 'menu'" />
          Menu
          <span v-if="attentionTotal" class="count">{{ shown(attentionTotal) }}<span class="visually-hidden"> waiting for you</span></span>
        </button>

        <div id="site-menu" :class="['menu', { 'menu--open': menuOpen }]">
          <ul class="links">
            <li v-for="page in PAGES" :key="page.name">
              <RouterLink :class="{ current: route.meta.section === page.name }" :to="{ name: page.name }">{{ page.label }}</RouterLink>
            </li>
          </ul>

          <div class="manage">
            <button
              ref="manageButton"
              type="button"
              :class="['manage__button', { current: managing }]"
              aria-controls="manage-links"
              :aria-expanded="manageOpen"
              @click="manageOpen = !manageOpen"
            >
              Manage
              <span v-if="attentionTotal" class="count">{{ shown(attentionTotal) }}<span class="visually-hidden"> waiting for you</span></span>
              <AppIcon name="chevron" />
            </button>
            <p class="manage__heading" aria-hidden="true">Manage</p>
            <ul id="manage-links" :class="['links', 'manage__links', { 'manage__links--open': manageOpen }]">
              <li v-for="page in managePages" :key="page.name">
                <RouterLink :to="{ name: page.name }">
                  {{ page.label }}
                  <span v-if="page.waiting" class="count">{{ shown(page.waiting) }}<span class="visually-hidden"> waiting for you</span></span>
                </RouterLink>
              </li>
              <li v-if="sessionInfo?.via === 'cookie'" class="manage__leave">
                <button type="button" :disabled="signingOut" @click="leave">Sign out</button>
                <p v-if="signOutFailed" role="alert">Could not sign out. Try again.</p>
              </li>
            </ul>
          </div>
        </div>
      </template>
    </nav>
  </header>
</template>

<style scoped>
.site-header {
  position: sticky;
  top: 0;
  z-index: 2;
  background: color-mix(in srgb, var(--ctp-mantle) 92%, transparent);
  backdrop-filter: blur(10px);
  border-bottom: 1px solid var(--border);
}

nav {
  display: flex;
  align-items: center;
  gap: var(--space-3) var(--space-6);
  width: min(100% - 2 * var(--space-4), 82rem);
  min-height: 3.5rem;
  margin: 0 auto;
}

nav > p {
  margin: 0;
}

.brand {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-2) 0;
  color: var(--text);
  font-weight: 700;
  letter-spacing: -0.02em;
  text-decoration: none;
}

.brand svg {
  width: 1.25rem;
  height: 1.25rem;
  color: var(--accent);
}

.menu {
  display: flex;
  flex: 1;
  align-items: center;
  gap: var(--space-2);
}

.links {
  display: flex;
  gap: var(--space-1);
  margin: 0;
  padding: 0;
  list-style: none;
}

.links a,
.links button,
.manage__button {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  min-height: 2.25rem;
  padding: 0 var(--space-3);
  border-radius: var(--radius);
  background: none;
  color: var(--text-muted);
  font-size: 0.9rem;
  font-weight: 550;
  text-decoration: none;
}

.links a:hover,
.links button:hover:not(:disabled),
.manage__button:hover:not(:disabled) {
  background: var(--surface-raised);
  color: var(--text);
}

.links a[aria-current='page'],
.current {
  background: var(--accent-soft);
  color: var(--text);
}

.count {
  min-width: 1.3rem;
  padding: 0 0.35rem;
  border-radius: var(--radius-pill);
  background: var(--warn);
  color: var(--ctp-crust);
  font-size: 0.75rem;
  font-weight: 700;
  line-height: 1.3rem;
  text-align: center;
}

.manage {
  position: relative;
  margin-left: auto;
}

.manage__heading,
.menu-button {
  display: none;
}

.manage__links {
  position: absolute;
  top: calc(100% + var(--space-2));
  right: 0;
  display: none;
  flex-direction: column;
  min-width: 14rem;
  padding: var(--space-2);
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-lg);
  background: var(--surface);
  box-shadow: 0 1rem 2.5rem rgb(0 0 0 / 35%);
}

.manage__links--open {
  display: flex;
}

.manage__links a,
.manage__links button {
  justify-content: space-between;
  width: 100%;
}

.manage__leave {
  margin-top: var(--space-1);
  padding-top: var(--space-1);
  border-top: 1px solid var(--border);
}

.manage__leave p {
  margin: 0;
  padding: var(--space-1) var(--space-3);
  color: var(--danger);
  font-size: 0.85rem;
}

@media (max-width: 48rem) {
  .menu-button {
    display: flex;
    align-items: center;
    gap: var(--space-2);
    min-height: 2.75rem;
    margin-left: auto;
  }

  /* Laid over the page, so opening the menu does not push away what was being read. */
  .menu {
    position: absolute;
    inset: 100% 0 auto;
    display: none;
    max-height: calc(100dvh - 3.5rem);
    padding: var(--space-3) var(--space-4) var(--space-6);
    overflow-y: auto;
    border-bottom: 1px solid var(--border-strong);
    background: var(--ctp-mantle);
  }

  .menu--open {
    display: grid;
  }

  .links,
  .manage__links {
    position: static;
    display: grid;
    padding: 0;
    border: 0;
    background: none;
    box-shadow: none;
  }

  .links a,
  .links button {
    min-height: 2.75rem;
    font-size: 1rem;
  }

  .manage {
    margin: 0;
    padding-top: var(--space-3);
    border-top: 1px solid var(--border);
  }

  .manage__button {
    display: none;
  }

  .manage__heading {
    display: block;
    margin: 0;
    padding: var(--space-1) var(--space-3);
    color: var(--text-muted);
    font-size: 0.85rem;
  }
}
</style>
