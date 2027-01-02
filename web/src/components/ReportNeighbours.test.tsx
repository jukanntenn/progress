import { afterEach, describe, expect, it } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { I18nextProvider } from 'react-i18next'
import i18n from '@/i18n'
import { ReportNeighbours } from './ReportNeighbours'

const PREVIOUS = {
  id: 11,
  report_type: 'repo_update',
  title: 'Newer report',
  commit_hash: 'abc',
  commit_count: 3,
  markpost_url: null,
  created_at: '2027-01-02T09:00:00+00:00',
}
const NEXT = {
  id: 9,
  report_type: 'changelog',
  title: 'Older report',
  commit_hash: 'def',
  commit_count: 1,
  markpost_url: null,
  created_at: '2026-12-30T09:00:00+00:00',
}

function renderNeighbours(previous: typeof PREVIOUS | null, next: typeof NEXT | null) {
  return render(
    <I18nextProvider i18n={i18n}>
      <MemoryRouter>
        <ReportNeighbours previous={previous} next={next} />
      </MemoryRouter>
    </I18nextProvider>,
  )
}

afterEach(() => {
  i18n.changeLanguage('en')
})

describe('ReportNeighbours', () => {
  it('links to both neighbours with title, type and the shortcut hint', () => {
    renderNeighbours(PREVIOUS, NEXT)
    const nav = screen.getByRole('navigation', { name: 'Report navigation' })
    const previous = within(nav).getByRole('link', { name: /Previous report: Newer report/ })
    const next = within(nav).getByRole('link', { name: /Next report: Older report/ })
    expect(previous).toHaveAttribute('href', '/reports/11')
    expect(next).toHaveAttribute('href', '/reports/9')
    expect(previous).toHaveTextContent('repo_update')
    expect(next).toHaveTextContent('changelog')
    expect(screen.getByText('Press P for the previous report, N for the next')).toBeInTheDocument()
  })

  it('replaces a missing neighbour with a disabled placeholder', () => {
    renderNeighbours(null, NEXT)
    const nav = screen.getByRole('navigation', { name: 'Report navigation' })
    expect(within(nav).getAllByRole('link')).toHaveLength(1)
    expect(
      within(nav).getByText('No newer report').closest('[aria-disabled="true"]'),
    ).toBeInTheDocument()
  })

  it('falls back to the untitled label', () => {
    renderNeighbours({ ...PREVIOUS, title: '' }, null)
    expect(
      screen.getByRole('link', { name: /Previous report: Untitled Report/ }),
    ).toBeInTheDocument()
  })
})
