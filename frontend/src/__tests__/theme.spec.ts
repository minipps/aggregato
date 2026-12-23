import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const page = document.documentElement

/** The module as a page load finds it. */
async function load() {
  vi.resetModules()
  return (await import('@/theme')).theme
}

beforeEach(() => localStorage.clear())
afterEach(() => {
  vi.restoreAllMocks()
  delete page.dataset['theme']
})

describe('theme', () => {
  it('follows the device until one is chosen, and again when that is taken back', async () => {
    const theme = await load()
    expect(theme.value).toBe('')
    expect(page.dataset['theme']).toBeUndefined()

    theme.value = 'light'
    expect(page.dataset['theme']).toBe('light')
    expect((await load()).value).toBe('light')

    theme.value = ''
    expect(page.dataset['theme']).toBeUndefined()
    expect((await load()).value).toBe('')
  })

  it('ignores a stored value it does not know', async () => {
    localStorage.setItem('theme', 'sepia')
    expect((await load()).value).toBe('')
  })

  it('still works where nothing can be stored', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('blocked') })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('blocked') })
    const theme = await load()
    theme.value = 'dark'
    expect(page.dataset['theme']).toBe('dark')
  })
})
