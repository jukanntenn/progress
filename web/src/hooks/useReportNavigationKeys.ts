/**
 * Reader shortcuts for the report detail page: P walks to the row above the
 * current report in the list (the nearest newer one), N to the row below it.
 *
 * Plain letters rather than arrows (which scroll the page); ignored while
 * typing, while an IME composition is in progress, and with any modifier held.
 */

import { useEffect } from 'react'
import { useNavigate } from 'react-router'
import type { ReportNeighbour } from '@/components/ReportNeighbours'

export function useReportNavigationKeys(
  previous: ReportNeighbour | null | undefined,
  next: ReportNeighbour | null | undefined,
) {
  const navigate = useNavigate()
  const previousId = previous?.id
  const nextId = next?.id

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (
        event.defaultPrevented ||
        event.metaKey ||
        event.ctrlKey ||
        event.altKey ||
        event.shiftKey
      )
        return
      if (event.isComposing) return
      const target = event.target as HTMLElement | null
      if (target && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName)))
        return
      const key = event.key.toLowerCase()
      if (key === 'p' && previousId != null) {
        navigate(`/reports/${previousId}`)
      } else if (key === 'n' && nextId != null) {
        navigate(`/reports/${nextId}`)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [navigate, previousId, nextId])
}
