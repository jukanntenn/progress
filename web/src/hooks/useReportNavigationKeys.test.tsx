import { afterEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useNavigate } from 'react-router'
import { useReportNavigationKeys } from './useReportNavigationKeys'

const navigateMock = vi.fn()

vi.mock('react-router', async () => {
  const actual = await vi.importActual<typeof import('react-router')>('react-router')
  return { ...actual, useNavigate: () => navigateMock }
})

const PREVIOUS = {
  id: 11,
  report_type: 'repo_update',
  title: 'Newer',
  commit_hash: '',
  commit_count: 1,
  created_at: '',
}
const NEXT = {
  id: 9,
  report_type: 'changelog',
  title: 'Older',
  commit_hash: '',
  commit_count: 1,
  created_at: '',
}

function Harness({
  previous,
  next,
}: {
  previous: typeof PREVIOUS | null
  next: typeof NEXT | null
}) {
  useNavigate()
  useReportNavigationKeys(previous, next)
  return (
    <>
      <input aria-label="Name" />
      <textarea aria-label="Notes" />
      <button type="button">Go</button>
    </>
  )
}

function renderHarness(
  previous: typeof PREVIOUS | null = PREVIOUS,
  next: typeof NEXT | null = NEXT,
) {
  render(
    <MemoryRouter>
      <Harness previous={previous} next={next} />
    </MemoryRouter>,
  )
}

afterEach(() => {
  navigateMock.mockClear()
})

describe('useReportNavigationKeys', () => {
  it('navigates to the previous report on P and the next report on N', async () => {
    const user = userEvent.setup()
    renderHarness()
    await user.keyboard('p')
    expect(navigateMock).toHaveBeenLastCalledWith('/reports/11')
    await user.keyboard('N')
    expect(navigateMock).toHaveBeenLastCalledWith('/reports/9')
  })

  it('ignores the keys while typing or when no neighbour exists on that side', async () => {
    const user = userEvent.setup()
    renderHarness(null, NEXT)
    await user.keyboard('p')
    expect(navigateMock).not.toHaveBeenCalled()
    await user.click(screen.getByRole('textbox', { name: 'Notes' }))
    await user.keyboard('n')
    expect(navigateMock).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Go' }))
    await user.keyboard('n')
    expect(navigateMock).toHaveBeenLastCalledWith('/reports/9')
  })

  it('ignores the keys with modifiers and during IME composition', async () => {
    const user = userEvent.setup()
    renderHarness()
    await user.keyboard('{Alt>}n{/Alt}')
    await user.keyboard('{Control>}p{/Control}')
    expect(navigateMock).not.toHaveBeenCalled()
    window.dispatchEvent(
      new KeyboardEvent('keydown', {
        key: 'n',
        isComposing: true,
        bubbles: true,
        cancelable: true,
      }),
    )
    expect(navigateMock).not.toHaveBeenCalled()
  })
})
