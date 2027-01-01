import { Fingerprint } from 'lucide-react'
import { PocketIdMark } from './PocketIdMark'

export type ProviderKind = 'pocket-id' | 'oidc'

export function ProviderIcon({
  kind,
  className,
}: {
  kind: ProviderKind
  className?: string | undefined
}) {
  if (kind === 'pocket-id') {
    return <PocketIdMark className={className} />
  }
  return <Fingerprint className={className} />
}

export function PocketIdBadge() {
  return (
    <span className="bg-foreground text-background flex h-5 w-5 shrink-0 items-center justify-center rounded-md p-0.5">
      <PocketIdMark className="h-full w-full" />
    </span>
  )
}
