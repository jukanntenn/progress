import { useEffect, useRef } from 'react'
import { useNavigate } from 'react-router'
import { useTranslation } from 'react-i18next'
import { Spinner } from '@/components/ui/Spinner'
import { fetchClient } from '@/api/client'
import { useAuth } from './useAuth'

function handoffCode(): string | null {
  const code = new URLSearchParams(window.location.hash.replace(/^#/, '')).get('code')
  return code || null
}

export default function LoginCallbackPage() {
  const { t } = useTranslation()
  const { completeSignIn } = useAuth()
  const navigate = useNavigate()
  const started = useRef(false)

  useEffect(() => {
    if (started.current) return
    started.current = true
    const code = handoffCode()
    if (!code) {
      navigate('/login', { replace: true })
      return
    }
    window.history.replaceState(null, '', window.location.pathname)
    void (async () => {
      const { data, response } = await fetchClient.POST('/api/v1/auth/oidc/token', {
        body: { code },
      })
      if (!response.ok || !data) {
        navigate('/login?error=code_invalid', { replace: true })
        return
      }
      const returnTo = data.return_to || '/reports'
      try {
        await completeSignIn({ access_token: data.access_token, refresh_token: data.refresh_token })
      } catch {
        navigate('/login?error=unknown', { replace: true })
        return
      }
      navigate(returnTo.startsWith('/') && !returnTo.startsWith('//') ? returnTo : '/reports', {
        replace: true,
      })
    })()
  }, [completeSignIn, navigate])

  return (
    <main className="flex min-h-screen items-center justify-center px-4">
      <div className="glass-card w-full max-w-sm rounded-2xl border p-6 text-center">
        <Spinner className="text-primary mx-auto h-8 w-8" />
        <h1 className="text-foreground mt-4 text-lg font-semibold tracking-tight">
          {t('auth.completingSignIn')}
        </h1>
        <p className="text-muted-foreground mt-1 text-sm">{t('auth.completingSignInHint')}</p>
      </div>
    </main>
  )
}
