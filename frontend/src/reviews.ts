/** Reviews as text. A provider's markup is never put into the page. */

import type { Opinion } from '@/api/types'

const BLOCKS = 'p, div, li, blockquote, h1, h2, h3, h4, h5, h6'
const BLANK_LINES = /\n\s*\n\s*/g

/** The words of a review, with its paragraphs and line breaks but without its markup. */
export function reviewText(opinion: Pick<Opinion, 'review_text' | 'review_format'>): string {
  const text = opinion.review_text ?? ''
  if (opinion.review_format !== 'html') return text.trim()
  // A parsed document that belongs to no window runs no script and loads no image.
  const { body } = new DOMParser().parseFromString(text, 'text/html')
  for (const hidden of body.querySelectorAll('script, style')) hidden.remove()
  for (const line of body.querySelectorAll('br')) line.replaceWith('\n')
  for (const block of body.querySelectorAll(BLOCKS)) block.append('\n\n')
  return (body.textContent ?? '').replace(BLANK_LINES, '\n\n').trim()
}
