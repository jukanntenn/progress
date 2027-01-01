/**
 * OidcSetupField: the ``auth.oidc`` config object rendered as a guided setup
 * instead of a bare form. Four steps — connect the provider, register Progress
 * as a client, paste the client ID, choose the sign-in policy — sit inside the
 * regular Authentication card and write through the form's own Save button.
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { FieldProps } from '@rjsf/utils'
import {
  AlertCircle,
  CheckCircle2,
  Copy,
  ExternalLink,
  Eye,
  EyeOff,
  RefreshCw,
  X,
} from 'lucide-react'
import { fetchClient } from '@/api/client'
import type { components } from '@/api/schema'
import { Button } from '@/components/ui/Button'
import { Input } from '@/components/ui/Input'
import { Label } from '@/components/ui/Label'
import { Spinner } from '@/components/ui/Spinner'
import { Switch } from '@/components/ui/Switch'
import { buttonVariants } from '@/components/ui/button-variants'
import { cn } from '@/lib/utils'

export interface OidcSetupValue {
  enabled: boolean
  issuer_url: string
  client_id: string
  client_secret: string
  redirect_url: string
  scopes: string
  provider_name: string
  auto_provision: boolean
  link_by_email: boolean
  superuser_groups: string[]
  allow_password_login: boolean
}

type Provider = NonNullable<components['schemas']['OidcDiscoveryResponse']['provider']>
type CheckState =
  | { status: 'idle' }
  | { status: 'checking' }
  | { status: 'ok'; provider: Provider }
  | { status: 'error'; code: string | null; message: string | null }

const DEFAULTS: OidcSetupValue = {
  enabled: false,
  issuer_url: '',
  client_id: '',
  client_secret: '',
  redirect_url: '',
  scopes: 'openid profile email',
  provider_name: '',
  auto_provision: true,
  link_by_email: false,
  superuser_groups: [],
  allow_password_login: true,
}

const COPIED_RESET_MS = 1500

function asValue(raw: unknown): OidcSetupValue {
  const source = (raw ?? {}) as Partial<OidcSetupValue>
  return {
    ...DEFAULTS,
    ...source,
    superuser_groups: Array.isArray(source.superuser_groups) ? source.superuser_groups : [],
  }
}

function SwitchRow({
  title,
  hint,
  checked,
  onChange,
  disabled,
  error,
}: {
  title: string
  hint: string
  checked: boolean
  onChange: (checked: boolean) => void
  disabled?: boolean
  error?: string | undefined
}) {
  return (
    <div className="flex items-start justify-between gap-4">
      <div className="min-w-0">
        <p className="text-foreground text-sm font-medium">{title}</p>
        <p className="text-muted-foreground mt-0.5 text-xs leading-relaxed">{hint}</p>
        {error && <p className="text-destructive mt-1 text-xs leading-relaxed">{error}</p>}
      </div>
      <Switch checked={checked} onCheckedChange={onChange} disabled={disabled} aria-label={title} />
    </div>
  )
}

function SecretInput({
  id,
  value,
  onChange,
  placeholder,
  disabled,
}: {
  id: string
  value: string
  onChange: (value: string) => void
  placeholder: string
  disabled?: boolean
}) {
  const { t } = useTranslation()
  const [revealed, setRevealed] = useState(false)
  return (
    <div className="flex">
      <Input
        id={id}
        type={revealed ? 'text' : 'password'}
        value={value ?? ''}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        autoComplete="off"
        disabled={disabled}
        className="rounded-r-none border-r-0"
      />
      <button
        type="button"
        onClick={() => setRevealed((v) => !v)}
        aria-label={revealed ? t('auth.hidePassword') : t('auth.showPassword')}
        aria-pressed={revealed}
        className="text-muted-foreground hover:text-foreground glass-input flex h-10 w-10 shrink-0 items-center justify-center rounded-l-md transition-colors focus-visible:ring-2 focus-visible:outline-none"
      >
        {revealed ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
      </button>
    </div>
  )
}

function CopyField({
  label,
  value,
  copied,
  onCopy,
}: {
  label: string
  value: string
  copied: boolean
  onCopy: () => void
}) {
  const { t } = useTranslation()
  return (
    <div className="space-y-1.5">
      <Label>{label}</Label>
      <div className="flex">
        <code className="glass-input h-10 min-w-0 flex-1 truncate rounded-l-md px-3 py-2.5 font-mono text-xs select-all">
          {value}
        </code>
        <button
          type="button"
          onClick={onCopy}
          className={cn(
            buttonVariants({ variant: 'outline', size: 'sm' }),
            'h-10 rounded-l-none border-l-0 font-mono text-xs',
          )}
        >
          {copied ? (
            <CheckCircle2 className="text-success h-4 w-4" />
          ) : (
            <Copy className="h-4 w-4" />
          )}
          <span>{copied ? t('oidc.copied') : t('oidc.copy')}</span>
        </button>
      </div>
    </div>
  )
}

function GroupChips({
  groups,
  onChange,
  disabled,
}: {
  groups: string[]
  onChange: (groups: string[]) => void
  disabled?: boolean
}) {
  const { t } = useTranslation()
  const [draft, setDraft] = useState('')
  const add = () => {
    const next = draft.trim()
    if (next && !groups.includes(next)) onChange([...groups, next])
    setDraft('')
  }
  return (
    <div className="space-y-1.5">
      <Label htmlFor="auth-oidc-groups">{t('oidc.superuserGroups')}</Label>
      <div className="glass-input flex min-h-10 flex-wrap items-center gap-1.5 rounded-md px-2 py-1.5">
        {groups.map((group) => (
          <span
            key={group}
            className="bg-accent text-accent-foreground inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs"
          >
            {group}
            <button
              type="button"
              onClick={() => onChange(groups.filter((g) => g !== group))}
              disabled={disabled}
              aria-label={t('oidc.removeGroup', { group })}
              className="hover:text-destructive ml-0.5"
            >
              <X className="h-3 w-3" />
            </button>
          </span>
        ))}
        <input
          id="auth-oidc-groups"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ',') {
              e.preventDefault()
              add()
            } else if (e.key === 'Backspace' && !draft && groups.length) {
              onChange(groups.slice(0, -1))
            }
          }}
          onBlur={add}
          placeholder={t('oidc.superuserGroupsPlaceholder')}
          disabled={disabled}
          className="placeholder:text-muted-foreground min-w-32 flex-1 bg-transparent text-sm focus:outline-none"
        />
      </div>
    </div>
  )
}

export function OidcSetupField(props: FieldProps) {
  const { t } = useTranslation()
  const { formData, onChange, rawErrors = [], errorSchema, disabled, readonly, fieldPathId } = props
  const value = asValue(formData)
  const locked = Boolean(disabled || readonly)
  const [check, setCheck] = useState<CheckState>({ status: 'idle' })
  const [redirectUri, setRedirectUri] = useState<string | null>(null)
  const [copied, setCopied] = useState<string | null>(null)
  const checkedIssuer = useRef<string | null>(null)
  const mounted = useRef(true)

  const update = useCallback(
    (patch: Partial<OidcSetupValue>) =>
      onChange({ ...asValue(formData), ...patch }, fieldPathId.path),
    [onChange, formData, fieldPathId.path],
  )

  const runCheck = useCallback(
    async (issuer: string) => {
      const issuer_url = issuer.trim()
      checkedIssuer.current = issuer_url
      if (issuer_url) setCheck({ status: 'checking' })
      const { data, response } = await fetchClient.POST('/api/v1/auth/oidc/discover', {
        body: { issuer_url },
      })
      if (!mounted.current || checkedIssuer.current !== issuer_url) return
      if (!response.ok || !data) {
        if (issuer_url) setCheck({ status: 'error', code: null, message: null })
        return
      }
      setRedirectUri(data.redirect_uri)
      if (!issuer_url) {
        setCheck({ status: 'idle' })
        return
      }
      if (data.provider) {
        setCheck({ status: 'ok', provider: data.provider })
        if (!value.provider_name && data.provider.name)
          update({ provider_name: data.provider.name })
      } else {
        setCheck({ status: 'error', code: data.error_code ?? null, message: data.error ?? null })
      }
    },
    [update, value.provider_name],
  )

  useEffect(() => {
    mounted.current = true
    void runCheck(value.issuer_url)
    return () => {
      mounted.current = false
    }
  }, [])

  const copy = async (key: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text)
      setCopied(key)
      window.setTimeout(
        () => setCopied((current) => (current === key ? null : current)),
        COPIED_RESET_MS,
      )
    } catch {
      setCopied(null)
    }
  }

  const providerName = check.status === 'ok' ? check.provider.name : null
  const nested = (errorSchema ?? {}) as Record<string, { __errors?: string[] } | undefined>
  const fieldError = (key: string) => nested[key]?.__errors?.join(' · ')
  const checkError = (state: Extract<CheckState, { status: 'error' }>) =>
    (state.code && t(`oidc.errors.${state.code}`, { defaultValue: '' })) ||
    state.message ||
    t('oidc.errors.unknown')

  return (
    <div className="space-y-5" data-testid="oidc-setup">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <p className="text-foreground text-sm font-medium">{t('oidc.enable')}</p>
          <p className="text-muted-foreground mt-0.5 text-xs leading-relaxed">{t('oidc.intro')}</p>
        </div>
        <Switch
          checked={value.enabled}
          onCheckedChange={(enabled) => update({ enabled })}
          disabled={locked}
          aria-label={t('oidc.enable')}
        />
      </div>

      {value.enabled && (
        <div className="border-border/60 bg-background/40 space-y-7 rounded-xl border p-4 sm:p-5">
          <section className="space-y-2">
            <h4 className="text-foreground text-sm font-semibold">{t('oidc.stepProvider')}</h4>
            <Label htmlFor="auth-oidc-issuer">{t('oidc.issuerLabel')}</Label>
            <div className="flex gap-2">
              <Input
                id="auth-oidc-issuer"
                value={value.issuer_url}
                onChange={(e) => update({ issuer_url: e.target.value })}
                onBlur={() => {
                  if (value.issuer_url.trim() !== checkedIssuer.current)
                    void runCheck(value.issuer_url)
                }}
                placeholder={t('oidc.issuerPlaceholder')}
                autoComplete="off"
                inputMode="url"
                disabled={locked}
                error={Boolean(fieldError('issuer_url'))}
              />
              <Button
                type="button"
                variant="outline"
                onClick={() => void runCheck(value.issuer_url)}
                disabled={locked || check.status === 'checking' || !value.issuer_url.trim()}
              >
                {check.status === 'checking' ? (
                  <Spinner className="h-4 w-4" />
                ) : (
                  <RefreshCw className="h-4 w-4" />
                )}
                {check.status === 'checking' ? t('oidc.checking') : t('oidc.check')}
              </Button>
            </div>
            <p className="text-muted-foreground text-xs leading-relaxed">{t('oidc.issuerHelp')}</p>
            {fieldError('issuer_url') && (
              <p className="text-destructive text-xs">{fieldError('issuer_url')}</p>
            )}
            {check.status === 'ok' && (
              <div
                role="status"
                className="border-success/40 bg-success/10 flex items-start gap-2 rounded-lg border p-3"
              >
                <CheckCircle2 className="text-success mt-0.5 h-4 w-4 shrink-0" />
                <div className="min-w-0">
                  <p className="text-foreground text-sm font-medium">
                    {t('oidc.connected', { name: check.provider.name })}
                  </p>
                  <p className="text-muted-foreground text-xs">{t('oidc.connectedHint')}</p>
                  <p className="text-muted-foreground mt-1 truncate font-mono text-xs">
                    {check.provider.issuer}
                  </p>
                </div>
              </div>
            )}
            {check.status === 'error' && (
              <div
                role="alert"
                className="border-destructive/40 bg-destructive/10 flex items-start gap-2 rounded-lg border p-3"
              >
                <AlertCircle className="text-destructive mt-0.5 h-4 w-4 shrink-0" />
                <div className="min-w-0">
                  <p className="text-destructive text-sm font-medium">
                    {t('oidc.connectionFailed')}
                  </p>
                  <p className="text-destructive/90 text-xs">{checkError(check)}</p>
                </div>
              </div>
            )}
          </section>

          {redirectUri && (
            <section className="space-y-3">
              <h4 className="text-foreground text-sm font-semibold">{t('oidc.stepClient')}</h4>
              <p className="text-muted-foreground text-xs leading-relaxed">
                {providerName
                  ? t('oidc.registerHelp', { name: providerName })
                  : t('oidc.registerHelpGeneric')}
              </p>
              <CopyField
                label={t('oidc.clientName')}
                value="Progress"
                copied={copied === 'name'}
                onCopy={() => void copy('name', 'Progress')}
              />
              <CopyField
                label={t('oidc.redirectUrl')}
                value={redirectUri}
                copied={copied === 'redirect'}
                onCopy={() => void copy('redirect', redirectUri)}
              />
              <div className="flex flex-wrap items-center gap-3">
                {check.status === 'ok' && (
                  <a
                    href={check.provider.client_setup_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className={buttonVariants({ variant: 'outline', size: 'sm' })}
                  >
                    <ExternalLink className="h-4 w-4" />
                    {t('oidc.openProvider', { name: check.provider.name })}
                  </a>
                )}
                <p className="text-muted-foreground min-w-40 flex-1 text-xs leading-relaxed">
                  {t('oidc.clientTypeHint')}
                </p>
              </div>
            </section>
          )}

          <section className="space-y-4">
            <h4 className="text-foreground text-sm font-semibold">{t('oidc.stepCredentials')}</h4>
            <div className="space-y-1.5">
              <Label htmlFor="auth-oidc-client-id">{t('oidc.clientId')}</Label>
              <Input
                id="auth-oidc-client-id"
                value={value.client_id}
                onChange={(e) => update({ client_id: e.target.value.trim() })}
                placeholder={t('oidc.clientIdPlaceholder')}
                autoComplete="off"
                disabled={locked}
                error={Boolean(fieldError('client_id'))}
              />
              {fieldError('client_id') && (
                <p className="text-destructive text-xs">{fieldError('client_id')}</p>
              )}
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="auth-oidc-client-secret">{t('oidc.clientSecret')}</Label>
              <SecretInput
                id="auth-oidc-client-secret"
                value={value.client_secret}
                onChange={(client_secret) => update({ client_secret })}
                placeholder={t('oidc.clientSecretPlaceholder')}
                disabled={locked}
              />
              <p className="text-muted-foreground text-xs leading-relaxed">
                {t('oidc.clientSecretHelp')}
              </p>
            </div>
          </section>

          <section className="space-y-4">
            <h4 className="text-foreground text-sm font-semibold">{t('oidc.stepPolicy')}</h4>
            <SwitchRow
              title={t('oidc.autoProvision')}
              hint={t('oidc.autoProvisionHelp')}
              checked={value.auto_provision}
              onChange={(auto_provision) => update({ auto_provision })}
              disabled={locked}
            />
            <SwitchRow
              title={t('oidc.linkByEmail')}
              hint={t('oidc.linkByEmailHelp')}
              checked={value.link_by_email}
              onChange={(link_by_email) => update({ link_by_email })}
              disabled={locked}
            />
            <div className="space-y-1.5">
              <GroupChips
                groups={value.superuser_groups}
                onChange={(superuser_groups) => update({ superuser_groups })}
                disabled={locked}
              />
              <p className="text-muted-foreground text-xs leading-relaxed">
                {t('oidc.superuserGroupsHelp')}
              </p>
            </div>
            <SwitchRow
              title={t('oidc.allowPassword')}
              hint={
                value.allow_password_login
                  ? t('oidc.allowPasswordHelp')
                  : t('oidc.allowPasswordLocked')
              }
              checked={value.allow_password_login}
              onChange={(allow_password_login) => update({ allow_password_login })}
              disabled={locked}
              error={fieldError('allow_password_login')}
            />
          </section>

          <details className="group">
            <summary className="text-muted-foreground hover:text-foreground cursor-pointer text-xs font-medium select-none">
              {t('oidc.advanced')}
            </summary>
            <div className="mt-3 space-y-4">
              <div className="space-y-1.5">
                <Label htmlFor="auth-oidc-provider-name">{t('oidc.buttonLabel')}</Label>
                <Input
                  id="auth-oidc-provider-name"
                  value={value.provider_name}
                  onChange={(e) => update({ provider_name: e.target.value })}
                  placeholder={providerName ?? 'Pocket ID'}
                  disabled={locked}
                />
                <p className="text-muted-foreground text-xs">{t('oidc.buttonLabelHelp')}</p>
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="auth-oidc-scopes">{t('oidc.scopes')}</Label>
                <Input
                  id="auth-oidc-scopes"
                  value={value.scopes}
                  onChange={(e) => update({ scopes: e.target.value })}
                  disabled={locked}
                  className="font-mono text-xs"
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="auth-oidc-redirect">{t('oidc.redirectOverride')}</Label>
                <Input
                  id="auth-oidc-redirect"
                  value={value.redirect_url}
                  onChange={(e) => update({ redirect_url: e.target.value.trim() })}
                  placeholder={redirectUri ?? ''}
                  disabled={locked}
                  className="font-mono text-xs"
                />
                <p className="text-muted-foreground text-xs">{t('oidc.redirectOverrideHelp')}</p>
              </div>
            </div>
          </details>
        </div>
      )}

      {rawErrors.length > 0 && (
        <ul className="text-destructive space-y-0.5 text-xs">
          {rawErrors.map((error, i) => (
            <li key={i}>{error}</li>
          ))}
        </ul>
      )}
    </div>
  )
}

export default OidcSetupField
