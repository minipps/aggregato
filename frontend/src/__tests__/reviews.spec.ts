import { describe, expect, it } from 'vitest'

import { reviewText } from '../reviews'

describe('review text', () => {
  it('keeps paragraphs and line breaks of a review in HTML, and none of its markup', () => {
    const review_text = '<p>Quiet &amp; <em>strange</em>.<br>Generous.</p>\n<p>Again <a href="https://example.org">soon</a>.</p>'
    expect(reviewText({ review_text, review_format: 'html' })).toBe('Quiet & strange.\nGenerous.\n\nAgain soon.')
  })

  it('drops what is not text at all', () => {
    const review_text = '<style>p { color: red }</style><script>window.broken = true</script><p>Fine.<img src=x onerror="window.broken = true"></p>'
    expect(reviewText({ review_text, review_format: 'html' })).toBe('Fine.')
    expect('broken' in window).toBe(false)
  })

  it('leaves other reviews as they were written', () => {
    expect(reviewText({ review_text: ' 1 < 2, <b>not markup</b> \n', review_format: 'plain' })).toBe('1 < 2, <b>not markup</b>')
    expect(reviewText({ review_text: null, review_format: null })).toBe('')
  })
})
