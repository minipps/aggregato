<script setup lang="ts">
/**
 * Site navigation: the archive's own pages up front, everything about running it under Manage.
 *
 * On a phone both live behind one Menu button.
 */
import { computed, ref, useTemplateRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { attention, attentionTotal } from '@/api/attention'
import { readonlyAccess, sessionInfo, signOut } from '@/api/session'
import AppIcon from '@/components/AppIcon.vue'
import { useOutside } from './outside'

const PAGES = [
  { name: 'home', label: 'Home' },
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
useOutside(header, close)
</script>

<template>
  <header ref="header" class="site-header" @keydown.esc="dismiss">
    <nav aria-label="Main">
      <RouterLink class="brand" :to="{ name: 'home' }">
        <!-- Four tiles of a grid, like the layout itself, shaped into a cat: aggregate + gato. -->
        <svg viewBox="0 0 20 20" fill="currentColor" stroke="currentColor" stroke-width="2" stroke-linejoin="round" aria-hidden="true">
          <path d="M2 2.2 6.3 5.8H10V9.8H2Z" />
          <path d="M18 2.2 13.7 5.8V9.8H18Z" opacity="0.55" />
          <path d="M2 13.5H5.3V18A3.3 3.3 0 0 1 2 14.7Z" opacity="0.55" />
          <path d="M9 13.5H18V14A4 4 0 0 1 14 18H9Z" />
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
  background: color-mix(in srgb, var(--bg) 88%, transparent);
  backdrop-filter: blur(10px);
}

nav {
  display: flex;
  align-items: center;
  gap: var(--space-3) var(--space-6);
  width: min(100% - 2 * var(--space-4), 82rem);
  min-height: 4rem;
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
  font-family: var(--font-round);
  font-size: var(--size-lg);
  font-weight: 700;
  text-decoration: none;
}

.brand svg {
  width: 1.5rem;
  height: 1.5rem;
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
  padding: 0 0.9rem;
  border-radius: var(--radius-pill);
  background: none;
  color: var(--text-muted);
  font-size: var(--size-sm);
  font-weight: 600;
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
  color: var(--on-accent);
  font-size: var(--size-xs);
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
  border: 1px solid var(--border);
  border-radius: var(--radius-xl);
  background: var(--surface);
  box-shadow: var(--shadow);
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
  font-size: var(--size-sm);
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
    max-height: calc(100dvh - 4rem);
    padding: var(--space-3) var(--space-4) var(--space-6);
    overflow-y: auto;
    border-radius: 0 0 var(--radius-xl) var(--radius-xl);
    background: var(--bg);
    box-shadow: var(--shadow);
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
    font-size: var(--size-md);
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
    font-size: var(--size-sm);
  }
}
</style>
