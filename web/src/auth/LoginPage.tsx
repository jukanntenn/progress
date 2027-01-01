import { zodResolver } from '@hookform/resolvers/zod'
import { useState } from 'react'
import { Navigate, useLocation, useNavigate } from 'react-router'
import { useForm } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { Eye, EyeOff, AlertCircle, User, Lock } from 'lucide-react'
import { z } from 'zod'
import { $api } from '@/api/client'
import type { components } from '@/api/schema'
import { ProviderIcon } from '@/components/brand/ProviderIcon'
import { Button } from '@/components/ui/Button'
import { Input } from '@/components/ui/Input'
import { Label } from '@/components/ui/Label'
import { buttonVariants } from '@/components/ui/button-variants'
import { useAuth } from './useAuth'

interface LocationState {
  from?: { pathname: string; search?: string }
}

type Providers = components['schemas']['AuthProvidersResponse']
type OidcProvider = components['schemas']['OidcProviderInfo']

const PASSWORD_ONLY: Providers = { password: { enabled: true }, oidc: null }

function sameOriginPath(value: string | null): string | null {
  return value && value.startsWith('/') && !value.startsWith('//') ? value : null
}

function intendedPath(location: { search: string; state: unknown }): string {
  const fromQuery = sameOriginPath(new URLSearchParams(location.search).get('returnTo'))
  if (fromQuery) return fromQuery
  const from = (location.state as LocationState | null)?.from
  return from?.pathname ? `${from.pathname}${from.search ?? ''}` : '/reports'
}

function ProviderButton({ provider, returnTo }: { provider: OidcProvider; returnTo: string }) {
  const { t } = useTranslation()
  const href = `${provider.start_url}?return_to=${encodeURIComponent(returnTo)}`
  return (
    <a href={href} className={buttonVariants({ size: 'lg', className: 'w-full' })}>
      <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-[5px] bg-white p-0.5 text-neutral-900">
        <ProviderIcon kind={provider.kind} className="h-full w-full" />
      </span>
      {t('auth.continueWith', { provider: provider.name })}
    </a>
  )
}

export default function LoginPage() {
  const { t } = useTranslation()
  const { login, isAuthenticated, isLoading } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const [showPassword, setShowPassword] = useState(false)
  const [globalError, setGlobalError] = useState<string | null>(null)

  const from = intendedPath(location)
  const providersQuery = $api.useQuery('get', '/api/v1/auth/providers')
  const providers: Providers =
    providersQuery.data?.password && typeof providersQuery.data.password.enabled === 'boolean'
      ? providersQuery.data
      : PASSWORD_ONLY
  const sso = providers.oidc
  const passwordEnabled = providers.password.enabled
  const errorCode = new URLSearchParams(location.search).get('error')
  const signInError = errorCode
    ? t(`auth.errors.${errorCode}`, { defaultValue: t('auth.errors.unknown') })
    : null

  const schema = z.object({
    username: z.string().min(3, t('auth.usernameTooShort')),
    password: z.string().min(8, t('auth.passwordTooShort')),
  })
  type FormValues = z.infer<typeof schema>

  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<FormValues>({
    resolver: zodResolver(schema),
    defaultValues: { username: '', password: '' },
  })

  if (isLoading || providersQuery.isPending) {
    return (
      <main className="flex min-h-screen items-center justify-center px-4">
        <div className="glass-card w-full max-w-sm rounded-xl border p-6">
          <div className="space-y-4">
            <div className="bg-muted mx-auto h-12 w-12 animate-pulse rounded-full" />
            <div className="bg-muted mx-auto h-6 w-32 animate-pulse rounded" />
            <div className="bg-muted h-4 w-full animate-pulse rounded" />
            <div className="bg-muted h-11 w-full animate-pulse rounded-lg" />
            <div className="bg-muted h-4 w-full animate-pulse rounded" />
            <div className="bg-muted h-10 w-full animate-pulse rounded-md" />
            <div className="bg-muted h-10 w-full animate-pulse rounded-md" />
          </div>
        </div>
      </main>
    )
  }

  if (isAuthenticated) return <Navigate to={from} replace />

  const onSubmit = async (values: FormValues) => {
    setGlobalError(null)
    try {
      await login(values.username, values.password)
      navigate(from, { replace: true })
    } catch (err) {
      const msg = err instanceof Error ? err.message : ''
      if (/invalid|incorrect|credentials|401/i.test(msg)) {
        setGlobalError(t('auth.invalidCredentials'))
      } else if (/disabled|inactive|deactivat/i.test(msg)) {
        setGlobalError(t('auth.accountDisabled'))
      } else {
        setGlobalError(t('auth.loginFailed'))
      }
    }
  }

  return (
    <main className="relative flex min-h-screen items-center justify-center overflow-hidden px-4 py-12">
      <div className="w-full max-w-sm">
        <div className="mb-8 text-center">
          <div className="glass-card mx-auto mb-4 flex h-14 w-14 items-center justify-center rounded-2xl border">
            <span className="text-primary text-2xl font-bold">P</span>
          </div>
          <h1 className="text-foreground text-2xl font-bold tracking-tight">
            {t('auth.welcomeHeading')}
          </h1>
          <p className="text-muted-foreground mt-1.5 text-sm">{t('auth.welcomeSubtitle')}</p>
        </div>

        <div className="glass-card rounded-2xl border p-6">
          {(signInError || globalError) && (
            <div
              role="alert"
              className="border-destructive/30 bg-destructive/10 mb-4 flex items-start gap-2 rounded-lg border p-3"
            >
              <AlertCircle className="text-destructive mt-0.5 h-4 w-4 shrink-0" />
              <p className="text-destructive text-sm">{signInError ?? globalError}</p>
            </div>
          )}

          {sso && <ProviderButton provider={sso} returnTo={from} />}

          {sso && passwordEnabled && (
            <div className="my-5 flex items-center gap-3">
              <span className="bg-border h-px flex-1" />
              <span className="text-muted-foreground text-xs">{t('auth.orWithPassword')}</span>
              <span className="bg-border h-px flex-1" />
            </div>
          )}

          {passwordEnabled && (
            <form
              onSubmit={handleSubmit(onSubmit)}
              className="space-y-4"
              data-testid="password-form"
            >
              <div className="space-y-1.5">
                <Label htmlFor="username">{t('auth.username')}</Label>
                <div className="relative">
                  <User className="text-muted-foreground absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2" />
                  <Input
                    id="username"
                    autoComplete="username"
                    autoFocus={!sso}
                    placeholder={t('auth.usernamePlaceholder')}
                    className="pl-9"
                    error={!!errors.username}
                    {...register('username')}
                  />
                </div>
                {errors.username && (
                  <p className="text-destructive text-xs">{errors.username.message}</p>
                )}
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="password">{t('auth.password')}</Label>
                <div className="relative">
                  <Lock className="text-muted-foreground absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2" />
                  <Input
                    id="password"
                    type={showPassword ? 'text' : 'password'}
                    autoComplete="current-password"
                    placeholder={t('auth.passwordPlaceholder')}
                    className="px-9"
                    error={!!errors.password}
                    {...register('password')}
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword((v) => !v)}
                    className="text-muted-foreground hover:text-foreground absolute inset-y-0 right-0 flex items-center px-3"
                    aria-label={showPassword ? t('auth.hidePassword') : t('auth.showPassword')}
                    tabIndex={-1}
                  >
                    {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                  </button>
                </div>
                {errors.password && (
                  <p className="text-destructive text-xs">{errors.password.message}</p>
                )}
              </div>

              <Button
                type="submit"
                variant={sso ? 'outline' : 'default'}
                className="w-full"
                disabled={isSubmitting}
              >
                {isSubmitting ? t('auth.signingIn') : t('auth.signIn')}
              </Button>
            </form>
          )}

          {sso && !passwordEnabled && (
            <p className="text-muted-foreground mt-4 text-center text-xs">
              {t('auth.passwordSignInOff')}
            </p>
          )}
        </div>
      </div>
    </main>
  )
}
