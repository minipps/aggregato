/** The words shown for the API's closed vocabularies. */

import type {
  Acquisition,
  Confidence,
  EntryKind,
  MediaFamily,
  MediaType,
  ProviderCapability,
  ProviderStatus,
  RunPhase,
  RunStatus,
  SubjectRef,
  SyncRun,
} from '@/api/types'

export const MEDIA_TYPES: Record<MediaType, { one: string; many: string }> = {
  film: { one: 'Film', many: 'Films' },
  tv: { one: 'TV', many: 'TV' },
  anime: { one: 'Anime', many: 'Anime' },
  book: { one: 'Book', many: 'Books' },
  comic: { one: 'Comic', many: 'Comics' },
  manga: { one: 'Manga', many: 'Manga' },
  album: { one: 'Album', many: 'Albums' },
  track: { one: 'Track', many: 'Tracks' },
  game: { one: 'Game', many: 'Games' },
  other: { one: 'Other', many: 'Other' },
}

export const MEDIA_FAMILIES: Record<MediaFamily, string> = {
  screen: 'Film and TV',
  print: 'Reading',
  audio: 'Music',
  interactive: 'Games',
  other: 'Other',
}

export const ENTRY_KINDS: Record<EntryKind, string> = {
  watch: 'Watched',
  rewatch: 'Rewatched',
  listen: 'Listened',
  read: 'Read',
  finish: 'Finished',
  progress: 'Progress',
  drop: 'Dropped',
}

export const PROVIDER_STATUSES: Record<ProviderStatus, string> = {
  disabled: 'Off',
  idle: 'Ready',
  syncing: 'Syncing',
  degraded: 'Failing',
  misconfigured: 'Needs setup',
}

export const RUN_STATUSES: Record<RunStatus, string> = {
  running: 'Running',
  success: 'Succeeded',
  partial: 'Partly done',
  failed: 'Failed',
}

export const RUN_PHASES: Record<RunPhase, string> = {
  starting: 'Starting',
  checking: 'Checking the connection',
  replaying: 'Reading kept records again',
  fetching: 'Fetching records',
  ingesting: 'Writing to the archive',
  finalizing: 'Finishing',
  finished: 'Finished',
  failed: 'Stopped with an error',
}

export const RUN_MODES: Record<SyncRun['mode'], string> = {
  incremental: 'Sync',
  full: 'Full sync',
  import: 'File import',
  replay: 'Record retry',
  check: 'Connection check',
}

export const CAPABILITIES: Record<ProviderCapability, string> = {
  poll: 'Automatic sync',
  backfill: 'Full history',
  file_import: 'File import',
  reports_deletes: 'Deletions',
  has_ratings: 'Ratings',
  has_reviews: 'Reviews',
  has_credits: 'Credits',
  now_playing: 'Now playing',
  scrapes: 'Reads web pages',
  push: 'Instant updates',
}

export const ACQUISITIONS: Record<Acquisition, string> = {
  api: 'API',
  feed: 'Feed',
  export: 'Exported file',
  scrape: 'Web pages',
}

/** How sure a link is, as a phrase that follows "linked". */
export const CONFIDENCES: Record<Confidence, string> = {
  asserted: 'by the provider',
  matched: 'by name',
  manual: 'by you',
}

/** The families in the order they are offered, each with its types. */
export const TYPES_BY_FAMILY: Record<MediaFamily, MediaType[]> = {
  screen: ['film', 'tv', 'anime'],
  print: ['book', 'comic', 'manga'],
  audio: ['album', 'track'],
  interactive: ['game'],
  other: ['other'],
}

const PARTS = ['season', 'episode', 'volume', 'chapter', 'disc', 'track'] as const

/** "season 2, episode 4", or nothing for the whole work. */
export function partLabel(ref: SubjectRef | null | undefined): string {
  if (!ref) return ''
  return PARTS.filter((part) => ref[part] !== undefined).map((part) => `${part} ${ref[part]}`).join(', ')
}

const WORD_BREAK = /_/g

/** `featured_performer` → "Featured performer", for words that need no wording of their own. */
export function sentence(value: string): string {
  const words = value.replace(WORD_BREAK, ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}

const ACRONYMS: Record<string, string> = { api: 'API', id: 'ID', rss: 'RSS', url: 'URL' }

/** `profile_url` → "Profile URL", for a setting whose provider gave it no title. */
export function settingLabel(name: string): string {
  return sentence(name).split(' ').map((word) => ACRONYMS[word.toLowerCase()] ?? word).join(' ')
}

/** "films, TV, and books", in the reader's own language. */
export function listed(items: string[]): string {
  return new Intl.ListFormat(undefined, { type: 'conjunction' }).format(items)
}

/** "1.2 MB", in decimal units. */
export function fileSize(bytes: number): string {
  const unit = Math.min(Math.floor(Math.log10(Math.max(bytes, 1)) / 3), 4)
  return new Intl.NumberFormat(undefined, {
    style: 'unit',
    unit: ['byte', 'kilobyte', 'megabyte', 'gigabyte', 'terabyte'][unit]!,
    unitDisplay: unit === 0 ? 'long' : 'short',
    maximumFractionDigits: unit > 1 ? 1 : 0,
  }).format(bytes / 1000 ** unit)
}

/** "1 record", "2 records". */
export function counted(count: number, one: string, many = `${one}s`): string {
  return `${new Intl.NumberFormat().format(count)} ${count === 1 ? one : many}`
}
