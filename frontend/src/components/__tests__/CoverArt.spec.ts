import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import CoverArt from '../CoverArt.vue'

const IMAGE = '/api/v1/media/image/abc'

function show(image: string | null = IMAGE, type: 'film' | 'album' = 'film') {
  return mount(CoverArt, { props: { title: 'Alien', type, image } })
}

/** jsdom loads nothing, so the size the browser would report is set by hand. */
async function load(wrapper: ReturnType<typeof show>, width: number): Promise<void> {
  const image = wrapper.get('img')
  Object.defineProperty(image.element, 'naturalWidth', { value: width, configurable: true })
  await image.trigger('load')
}

describe('cover art', () => {
  it('is square for music only', () => {
    expect(show(IMAGE, 'album').classes()).toContain('cover--square')
    expect(show(IMAGE, 'film').classes()).not.toContain('cover--square')
  })

  it('shows the title instead of the pixel the server sends for an image it could not fetch', async () => {
    const wrapper = show()
    await load(wrapper, 400)
    expect(wrapper.find('img').exists()).toBe(true)

    await load(wrapper, 1)
    expect(wrapper.find('img').exists()).toBe(false)
    expect(wrapper.text()).toBe('Alien')
  })

  it('tries again when the artwork changes', async () => {
    const wrapper = show()
    await wrapper.get('img').trigger('error')
    expect(wrapper.find('img').exists()).toBe(false)

    await wrapper.setProps({ image: `${IMAGE}d` })
    expect(wrapper.find('img').exists()).toBe(true)
  })
})
