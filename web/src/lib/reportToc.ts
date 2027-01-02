/**
 * TOC extraction for the report detail page: the h2/h3 ATX headings of a
 * markdown body, in document order, with the same ids rehype-slug gives the
 * rendered headings (both come from github-slugger over the heading's visible
 * text). Fenced code blocks are skipped so a `#` line inside one is never a
 * heading, and inline syntax (links, emphasis, code spans, tags) collapses to
 * the text a reader sees — the raw `[label](url)` would both display badly and
 * slug differently from the rendered heading.
 */

import GithubSlugger from 'github-slugger'
import type { TocItem } from '@/components/Toc'

const HEADING_RE = /^(#{2,3})\s+(.+?)\s*$/
const FENCE_RE = /^\s{0,3}(`{3,}|~{3,})/
const LINK_RE = /\[([^\]]+)\]\([^)]*\)/g
const TAG_RE = /<[^>]+>/g
const MARKUP_RE = /[*_`~]+/g

export function headingLabel(text: string): string {
  return text.replace(LINK_RE, '$1').replace(TAG_RE, '').replace(MARKUP_RE, '').trim()
}

export function extractTocItems(content: string): TocItem[] {
  const slugger = new GithubSlugger()
  const items: TocItem[] = []
  let inFence = false
  for (const line of content.split('\n')) {
    if (FENCE_RE.test(line)) {
      inFence = !inFence
      continue
    }
    if (inFence) continue
    const match = HEADING_RE.exec(line)
    if (!match) continue
    const [prefix, raw] = match.slice(1) as [string, string]
    const label = headingLabel(raw)
    items.push({ id: slugger.slug(label), text: label, level: prefix.length })
  }
  return items
}
