import { describe, expect, it } from 'vitest'
import { extractTocItems, headingLabel } from './reportToc'

describe('headingLabel', () => {
  it('collapses link syntax to its text', () => {
    expect(headingLabel('[u-tools 更新日志](https://example.com/a?b=1)')).toBe('u-tools 更新日志')
  })

  it('drops emphasis, code spans and inline tags', () => {
    expect(headingLabel('**Bold** and `code` <small>v1</small>')).toBe('Bold and code v1')
  })
})

describe('extractTocItems', () => {
  it('keeps h2/h3 in order and skips fenced code and deeper headings', () => {
    const content = [
      '## [Tracker](https://example.com)',
      '### 5.4.0',
      '#### Added',
      '- item',
      '```python',
      '# not a heading',
      '### still inside the fence',
      '```',
      '## Next',
    ].join('\n')
    expect(extractTocItems(content)).toEqual([
      { id: 'tracker', text: 'Tracker', level: 2 },
      { id: '540', text: '5.4.0', level: 3 },
      { id: 'next', text: 'Next', level: 2 },
    ])
  })

  it('gives duplicate headings distinct ids like the rendered document', () => {
    const items = extractTocItems('## Fixed\n## Fixed')
    expect(items.map((i) => i.id)).toEqual(['fixed', 'fixed-1'])
  })

  it('returns nothing for an empty body', () => {
    expect(extractTocItems('')).toEqual([])
  })
})
