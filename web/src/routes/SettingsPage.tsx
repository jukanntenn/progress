import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router'
import { useTranslation } from 'react-i18next'
import { Eye, EyeOff, AlertCircle, Unlink } from 'lucide-react'
import { $api, fetchClient } from '@/api/client'
import { ProviderIcon } from '@/components/brand/ProviderIcon'
import { Button } from '@/components/ui/Button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/Card'
import { Input } from '@/components/ui/Input'
import { Label } from '@/components/ui/Label'
import { Spinner } from '@/components/ui/Spinner'
import { useToast } from '@/components/providers/useToast'
import { useAuth } from '@/auth/useAuth'

function PasswordField({
  id,
  label,
  value,
  onChange,
  placeholder,
  error,
}: {
  id: string
  label: string
  value: string
  onChange: (v: string) => void
  placeholder?: string
  error?: string | null
}) {
  const { t } = useTranslation()
  const [visible, setVisible] = useState(false)
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>{label}</Label>
      <div className="relative">
        <Input
          id={id}
          type={visible ? 'text' : 'password'}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={placeholder}
          error={!!error}
          autoComplete={id === 'currentPassword' ? 'current-password' : 'new-password'}
          className="pr-10"
        />
        <button
          type="button"
          onClick={() => setVisible((v) => !v)}
          className="text-muted-foreground hover:text-foreground absolute inset-y-0 right-0 flex h-full w-9 items-center justify-center"
          aria-label={visible ? t('settings.hidePassword') : t('settings.showPassword')}
        >
          {visible ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
        </button>
      </div>
      {error && <p className="text-destructive text-xs">{error}</p>}
    </div>
  )
}

function IdentityCard() {
  const { t } = useTranslation()
  const { toast } = useToast()
  const { user, refreshUser } = useAuth()
  const [searchParams, setSearchParams] = useSearchParams()
  const providersQuery = $api.useQuery('get', '/api/v1/auth/providers')
  const linkMutation = $api.useMutation('post', '/api/v1/auth/oidc/link')
  const unlinkMutation = $api.useMutation('delete', '/api/v1/auth/oidc/identity')
  const sso = providersQuery.data?.oidc ?? null

  useEffect(() => {
    const linked = searchParams.get('link')
    const failure = searchParams.get('link_error')
    if (!linked && !failure) return
    if (linked === 'ok') {
      const provider = sso?.name ?? 'Single sign-on'
      toast({ title: t('settings.linkDone', { provider }), variant: 'success' })
    } else if (failure) {
      const reason = t(`settings.linkErrors.${failure}`, {
        defaultValue: t('settings.linkErrors.unknown'),
      })
      toast({ title: t('settings.linkFailed'), description: reason, variant: 'error' })
    }
    setSearchParams({}, { replace: true })
  }, [])

  if (!user) return null
  const provider = sso?.name ?? user.oidc_issuer ?? ''
  const linked = Boolean(user.oidc_issuer)

  return (
    <Card data-testid="identity-card">
      <CardHeader>
        <CardTitle>{t('settings.identity')}</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        {linked ? (
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="flex min-w-0 items-start gap-3">
              <span className="bg-foreground text-background mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg p-1.5">
                <ProviderIcon kind={sso?.kind ?? 'oidc'} className="h-full w-full" />
              </span>
              <div className="min-w-0">
                <p className="text-foreground text-sm font-medium">
                  {t('settings.identityLinked', { provider })}
                </p>
                <p className="text-muted-foreground truncate font-mono text-xs">
                  {user.oidc_issuer}
                </p>
                <p className="text-muted-foreground mt-1 text-xs leading-relaxed">
                  {user.has_password
                    ? t('settings.identityLinkedHint', { provider })
                    : t('settings.identityNoPassword')}
                </p>
              </div>
            </div>
            <Button
              variant="outline"
              size="sm"
              disabled={!user.has_password || unlinkMutation.isPending}
              onClick={() =>
                unlinkMutation.mutate(undefined, {
                  onSuccess: async () => {
                    await refreshUser()
                    toast({ title: t('settings.unlinkDone'), variant: 'success' })
                  },
                  onError: () => toast({ title: t('settings.linkFailed'), variant: 'error' }),
                })
              }
            >
              {unlinkMutation.isPending ? (
                <Spinner className="h-4 w-4" />
              ) : (
                <Unlink className="h-4 w-4" />
              )}
              {t('settings.unlink')}
            </Button>
          </div>
        ) : sso ? (
          <div className="space-y-3">
            <p className="text-muted-foreground text-sm">{t('settings.identityNone')}</p>
            <p className="text-muted-foreground text-xs leading-relaxed">
              {t('settings.linkProviderHint', { provider })}
            </p>
            <Button
              className="w-full sm:w-auto"
              disabled={linkMutation.isPending}
              onClick={() =>
                linkMutation.mutate(undefined, {
                  onSuccess: (result) => {
                    if (result.url) window.location.assign(result.url)
                  },
                  onError: () => toast({ title: t('settings.linkFailed'), variant: 'error' }),
                })
              }
            >
              <span className="bg-foreground text-background flex h-5 w-5 shrink-0 items-center justify-center rounded-md p-0.5">
                <ProviderIcon kind={sso.kind} className="h-full w-full" />
              </span>
              {t('settings.linkProvider', { provider })}
            </Button>
          </div>
        ) : (
          <p className="text-muted-foreground text-sm">{t('settings.identityNoProvider')}</p>
        )}
      </CardContent>
    </Card>
  )
}

export default function SettingsPage() {
  const { t } = useTranslation()
  const { user, refreshUser } = useAuth()
  const [currentPassword, setCurrentPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [globalError, setGlobalError] = useState<string | null>(null)
  const [fieldError, setFieldError] = useState<string | null>(null)
  const [success, setSuccess] = useState('')
  const [submitting, setSubmitting] = useState(false)

  const needsFirstPassword = user?.has_password === false
  const passwordsMatch = newPassword === confirmPassword
  const sameAsCurrent = newPassword.length > 0 && newPassword === currentPassword
  const confirmError =
    confirmPassword.length > 0 && !passwordsMatch ? t('settings.passwordMismatch') : null
  const newError = sameAsCurrent ? t('settings.passwordSameAsCurrent') : null
  const currentFilled = needsFirstPassword || currentPassword.length > 0
  const canSubmit =
    currentFilled && newPassword.length >= 8 && passwordsMatch && !sameAsCurrent && !submitting

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setGlobalError(null)
    setFieldError(null)
    setSuccess('')
    if (!passwordsMatch) {
      setFieldError(t('settings.passwordMismatch'))
      return
    }
    if (sameAsCurrent) {
      setFieldError(t('settings.passwordSameAsCurrent'))
      return
    }
    setSubmitting(true)
    try {
      const { response } = await fetchClient.POST('/api/v1/auth/change-password', {
        body: { current_password: currentPassword, new_password: newPassword },
      })
      if (!response.ok) {
        const body = await response.json().catch(() => null)
        const msg = body?.error?.message ?? 'Failed to change password'
        if (/current|incorrect|invalid/i.test(msg)) {
          setFieldError(t('settings.incorrectPassword'))
        } else {
          setGlobalError(msg)
        }
        return
      }
      await refreshUser()
      setSuccess(needsFirstPassword ? t('settings.passwordSet') : t('settings.passwordChanged'))
      setCurrentPassword('')
      setNewPassword('')
      setConfirmPassword('')
    } catch (err) {
      setGlobalError(err instanceof Error ? err.message : 'Failed to change password')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="space-y-6">
      <IdentityCard />

      <div className="space-y-4">
        <h2 className="text-muted-foreground font-mono text-sm font-semibold tracking-wide uppercase">
          {needsFirstPassword ? t('settings.setPassword') : t('settings.changePassword')}
        </h2>
        <Card>
          <CardHeader>
            <CardTitle>
              {needsFirstPassword ? t('settings.setPassword') : t('settings.changePassword')}
            </CardTitle>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleSubmit} className="space-y-5">
              <div className="text-muted-foreground text-sm">
                {t('settings.userLabel', { username: user?.username ?? '' })}
              </div>
              {needsFirstPassword && (
                <p className="text-muted-foreground text-sm leading-relaxed">
                  {t('settings.setPasswordHint')}
                </p>
              )}

              {globalError && (
                <div className="border-destructive/30 bg-destructive/10 flex items-start gap-2 rounded-lg border p-3">
                  <AlertCircle className="text-destructive mt-0.5 h-4 w-4 shrink-0" />
                  <p className="text-destructive text-sm">{globalError}</p>
                </div>
              )}

              {!needsFirstPassword && (
                <PasswordField
                  id="currentPassword"
                  label={t('settings.currentPassword')}
                  value={currentPassword}
                  onChange={setCurrentPassword}
                  error={fieldError}
                />
              )}

              <PasswordField
                id="newPassword"
                label={t('settings.newPassword')}
                value={newPassword}
                onChange={setNewPassword}
                placeholder={t('settings.newPasswordPlaceholder')}
                error={newError ?? (needsFirstPassword ? fieldError : null)}
              />

              <PasswordField
                id="confirmPassword"
                label={t('settings.confirmPassword')}
                value={confirmPassword}
                onChange={setConfirmPassword}
                error={confirmError}
              />

              {success && <p className="text-sm text-green-600">{success}</p>}

              <Button type="submit" disabled={!canSubmit} className="w-full">
                {submitting ? t('settings.changing') : t('settings.submit')}
              </Button>
            </form>
          </CardContent>
        </Card>
      </div>
    </div>
  )
}
