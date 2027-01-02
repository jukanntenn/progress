/**
 * ReportNeighbours: previous/next navigation for the report detail page.
 *
 * "Previous" is the report the list shows above the current one (the nearest
 * newer row), "next" the one below it — the same order `GET /api/v1/reports`
 * pages through, so the cards walk the list the reader came from. Each card
 * shows the neighbour's title and date so the direction is unambiguous.
 */

import { Link } from 'react-router'
import { useTranslation } from 'react-i18next'
import { ChevronLeft, ChevronRight } from 'lucide-react'
import type { components } from '@/api/schema'
import { formatDateTime } from '@/lib/format'
import { cn } from '@/lib/utils'

export type ReportNeighbour = components['schemas']['ReportSummary']

interface ReportNeighboursProps {
  previous: ReportNeighbour | null | undefined
  next: ReportNeighbour | null | undefined
}

const CARD = 'flex min-h-20 items-center gap-3 rounded-xl border px-4 py-3 transition-colors'
const CARD_LINK =
  'border-border/60 hover:border-border hover:bg-accent/40 focus-visible:ring-ring/50 focus-visible:ring-2 focus-visible:outline-none'

function Kbd({ children }: { children: string }) {
  return (
    <kbd className="border-border/60 bg-muted/40 rounded border px-1.5 py-0.5 font-mono text-[10px] font-medium">
      {children}
    </kbd>
  )
}

function NeighbourCard({
  report,
  direction,
}: {
  report: ReportNeighbour | null | undefined
  direction: 'previous' | 'next'
}) {
  const { t } = useTranslation()
  const previous = direction === 'previous'
  const Icon = previous ? ChevronLeft : ChevronRight
  const label = previous ? t('reports.previousReport') : t('reports.nextReport')
  const shortcut = previous ? 'P' : 'N'
  const emptyLabel = previous ? t('reports.noPreviousReport') : t('reports.noNextReport')

  if (!report) {
    return (
      <div
        className={cn(CARD, 'text-muted-foreground cursor-default text-sm')}
        aria-disabled="true"
      >
        <Icon className="h-4 w-4 shrink-0 opacity-40" aria-hidden="true" />
        <span>{emptyLabel}</span>
      </div>
    )
  }

  return (
    <Link
      to={`/reports/${report.id}`}
      className={cn(CARD, CARD_LINK, !previous && 'flex-row-reverse text-right')}
      aria-label={`${label}: ${report.title || t('reports.untitled')}`}
    >
      <Icon className="text-muted-foreground h-5 w-5 shrink-0" aria-hidden="true" />
      <div className="min-w-0 flex-1">
        <div
          className={cn(
            'text-muted-foreground flex items-center gap-1.5 text-xs',
            !previous && 'justify-end',
          )}
        >
          <span>
            {label} <Kbd>{shortcut}</Kbd>
          </span>
        </div>
        <div className="text-foreground mt-0.5 truncate text-sm font-medium">
          {report.title || t('reports.untitled')}
        </div>
        <div className="text-muted-foreground mt-0.5 text-xs">
          <span className="border-border/50 bg-muted/30 mr-2 rounded border px-1.5 py-0.5">
            {report.report_type}
          </span>
          <time>{formatDateTime(report.created_at)}</time>
        </div>
      </div>
    </Link>
  )
}

export function ReportNeighbours({ previous, next }: ReportNeighboursProps) {
  const { t } = useTranslation()
  return (
    <footer className="mt-6">
      <nav aria-label={t('reports.neighbours')} className="grid gap-3 sm:grid-cols-2">
        <NeighbourCard report={previous} direction="previous" />
        <NeighbourCard report={next} direction="next" />
      </nav>
      <p className="text-muted-foreground mt-3 text-center text-xs">{t('reports.keyboardHint')}</p>
    </footer>
  )
}

export default ReportNeighbours
