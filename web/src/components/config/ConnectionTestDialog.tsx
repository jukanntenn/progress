/**
 * ConnectionTestDialog: per-target results of a config section connection test
 * (`POST /api/v1/config/{section}/test`). Lists every probed endpoint with its
 * outcome, HTTP status, elapsed time and — on failure — the redacted error, so
 * a mistyped URL or a wrong key is visible while the form is still open.
 */

import { useTranslation } from 'react-i18next'
import { CircleCheck, CircleX, Clock } from 'lucide-react'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/Dialog'
import { cn } from '@/lib/utils'

export interface ConnectionTestResultItem {
  target: string
  url: string
  ok: boolean
  status_code?: number | null
  elapsed_ms: number
  error?: string | null
}

interface ConnectionTestDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  results: ConnectionTestResultItem[]
}

export function ConnectionTestDialog({ open, onOpenChange, results }: ConnectionTestDialogProps) {
  const { t } = useTranslation()
  const failed = results.filter((r) => !r.ok).length

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>{t('config.testConnectionTitle')}</DialogTitle>
          <DialogDescription>{t('config.testConnectionDescription')}</DialogDescription>
        </DialogHeader>

        <div
          className={cn(
            'mb-4 rounded-md border px-3 py-2 text-sm font-medium',
            failed === 0
              ? 'border-success/40 bg-success/10 text-success'
              : 'border-destructive/40 bg-destructive/10 text-destructive',
          )}
          role="status"
        >
          {failed === 0
            ? t('config.testConnectionOk')
            : t('config.testConnectionPartialFailure', { failed, total: results.length })}
        </div>

        <ul
          className="max-h-[60vh] divide-y overflow-y-auto"
          aria-label={t('config.testConnectionResults')}
        >
          {results.map((result) => (
            <li key={`${result.target}-${result.url}`} className="flex items-start gap-3 py-3">
              <span
                className={cn('mt-0.5 shrink-0', result.ok ? 'text-success' : 'text-destructive')}
                aria-hidden="true"
              >
                {result.ok ? <CircleCheck className="h-5 w-5" /> : <CircleX className="h-5 w-5" />}
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-foreground text-sm font-semibold">{result.target}</span>
                  {result.status_code != null && (
                    <span
                      className={cn(
                        'rounded border px-1.5 py-0.5 font-mono text-xs',
                        result.ok
                          ? 'border-success/40 text-success'
                          : 'border-destructive/40 text-destructive',
                      )}
                    >
                      HTTP {result.status_code}
                    </span>
                  )}
                  <span className="text-muted-foreground inline-flex items-center gap-1 text-xs">
                    <Clock className="h-3 w-3" />
                    {t('config.testConnectionElapsed', { ms: result.elapsed_ms })}
                  </span>
                </div>
                {result.url && (
                  <div
                    className="text-muted-foreground truncate font-mono text-xs"
                    title={result.url}
                  >
                    {result.url}
                  </div>
                )}
                {!result.ok && result.error && (
                  <div className="text-destructive mt-1 font-mono text-xs break-words">
                    {result.error}
                  </div>
                )}
              </div>
            </li>
          ))}
        </ul>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            {t('common.close')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export default ConnectionTestDialog
