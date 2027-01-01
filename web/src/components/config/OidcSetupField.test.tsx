import { describe, expect, it, beforeAll, beforeEach, vi } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { I18nextProvider } from 'react-i18next'
import i18n from '@/i18n'
import { ConfigForm } from '@/components/config/ConfigForm'
import type { OidcSetupValue } from '@/components/config/OidcSetupField'

const { mockPost } = vi.hoisted(() => ({ mockPost: vi.fn() }))
vi.mock('@/api/client', () => ({
  fetchClient: { POST: mockPost },
  $api: { useQuery: vi.fn(), useMutation: vi.fn() },
}))

const REDIRECT_URI = 'https://progress.example.com/api/v1/auth/oidc/callback'
const STRING = { type: 'string', default: '' }
const FLAG = { type: 'boolean', default: true }

const SCHEMA = {
  type: 'object',
  required: ['auth'],
  properties: {
    auth: {
      type: 'object',
      required: ['oidc'],
      properties: { oidc: { $ref: '#/$defs/OidcConfig' } },
    },
  },
  $defs: {
    OidcConfig: {
      title: 'OidcConfig',
      type: 'object',
      ui_widget: 'oidc-setup',
      additionalProperties: false,
      required: [
        'enabled',
        'issuer_url',
        'client_id',
        'client_secret',
        'redirect_url',
        'scopes',
        'provider_name',
        'auto_provision',
        'link_by_email',
        'superuser_groups',
        'allow_password_login',
      ],
      properties: {
        enabled: { type: 'boolean', default: false },
        issuer_url: STRING,
        client_id: STRING,
        client_secret: { type: 'string', format: 'password', default: '' },
        redirect_url: STRING,
        scopes: { type: 'string', default: 'openid profile email' },
        provider_name: STRING,
        auto_provision: FLAG,
        link_by_email: { type: 'boolean', default: false },
        superuser_groups: { type: 'array', items: { type: 'string' }, default: [] },
        allow_password_login: FLAG,
      },
    },
  },
}

const POCKET_ID = {
  name: 'Pocket ID',
  kind: 'pocket-id',
  issuer: 'https://id.example.com',
  authorization_endpoint: 'https://id.example.com/authorize',
  token_endpoint: 'https://id.example.com/api/oidc/token',
  userinfo_endpoint: 'https://id.example.com/api/oidc/userinfo',
  jwks_uri: 'https://id.example.com/.well-known/jwks.json',
  end_session_endpoint: 'https://id.example.com/api/oidc/end-session',
  scopes: ['openid', 'profile', 'email'],
  signing_algs: ['RS256'],
  client_setup_url: 'https://id.example.com/settings/admin/clients?new',
}

function formData(overrides: Partial<OidcSetupValue> = {}) {
  return { auth: { oidc: { enabled: true, superuser_groups: [], ...overrides } as OidcSetupValue } }
}

function discoverResponse(overrides: object = {}) {
  return {
    data: {
      redirect_uri: REDIRECT_URI,
      provider: null,
      error_code: null,
      error: null,
      ...overrides,
    },
    response: { ok: true } as Response,
  }
}

function renderField({
  data = formData(),
  extraErrors,
}: { data?: ReturnType<typeof formData>; extraErrors?: Record<string, unknown> } = {}) {
  const onChange = vi.fn()
  render(
    <I18nextProvider i18n={i18n}>
      <ConfigForm
        sectionName="core"
        schema={SCHEMA as never}
        formData={data}
        extraErrors={extraErrors as never}
        onChange={onChange}
        onSubmit={() => undefined}
      />
    </I18nextProvider>,
  )
  return onChange
}

beforeAll(async () => {
  await i18n.changeLanguage('en')
})

beforeEach(() => {
  mockPost.mockReset()
  mockPost.mockResolvedValue(discoverResponse())
})

describe('OidcSetupField', () => {
  it('keeps the steps hidden until single sign-on is enabled', async () => {
    renderField({ data: formData({ enabled: false }) })
    expect(screen.getByRole('switch', { name: 'Enable single sign-on' })).toHaveAttribute(
      'aria-checked',
      'false',
    )
    expect(screen.queryByText('1. Connect your provider')).not.toBeInTheDocument()
  })

  it('shows the registration details as soon as the redirect URL is known', async () => {
    renderField()
    await screen.findByText(REDIRECT_URI)
    expect(mockPost).toHaveBeenCalledWith('/api/v1/auth/oidc/discover', {
      body: { issuer_url: '' },
    })
    expect(
      screen.getByText('Register Progress as an OpenID Connect client with these details.'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /open/i })).not.toBeInTheDocument()
  })

  it('recognises Pocket ID, links to its client setup and names the button after it', async () => {
    mockPost.mockImplementation((_url: string, init: { body: { issuer_url: string } }) => {
      const issuer = init.body.issuer_url
      return Promise.resolve(
        issuer ? discoverResponse({ provider: POCKET_ID }) : discoverResponse(),
      )
    })
    const onChange = renderField()
    await screen.findByText(REDIRECT_URI)
    fireEvent.change(screen.getByLabelText('Provider URL'), {
      target: { value: 'https://id.example.com' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Check connection' }))
    await screen.findByText('Connected to Pocket ID')
    expect(mockPost).toHaveBeenCalledWith('/api/v1/auth/oidc/discover', {
      body: { issuer_url: 'https://id.example.com' },
    })
    const open = screen.getByRole('link', { name: 'Open Pocket ID' })
    expect(open).toHaveAttribute('href', 'https://id.example.com/settings/admin/clients?new')
    const latest = onChange.mock.calls.at(-1)?.[0] as { auth: { oidc: OidcSetupValue } }
    expect(latest.auth.oidc.provider_name).toBe('Pocket ID')
    expect(latest.auth.oidc.issuer_url).toBe('https://id.example.com')
  })

  it('keeps a provider name the administrator already chose', async () => {
    mockPost.mockResolvedValue(discoverResponse({ provider: POCKET_ID }))
    const onChange = renderField({
      data: formData({ issuer_url: 'https://id.example.com', provider_name: 'Our SSO' }),
    })
    await screen.findByText('Connected to Pocket ID')
    const names = onChange.mock.calls.map(
      (call) => (call[0] as { auth: { oidc: OidcSetupValue } }).auth.oidc.provider_name,
    )
    expect(names).not.toContain('Pocket ID')
    expect(names.at(-1)).toBe('Our SSO')
  })

  it('says why a provider could not be used', async () => {
    mockPost.mockResolvedValue(
      discoverResponse({
        error_code: 'issuer_mismatch',
        error: 'the provider identifies as someone else',
      }),
    )
    renderField({ data: formData({ issuer_url: 'https://wrong.example.com' }) })
    await screen.findByRole('alert')
    expect(screen.getByRole('alert')).toHaveTextContent('identifies itself as a different issuer')
    expect(screen.getByText('Could not connect')).toBeInTheDocument()
  })

  it('falls back to the provider message for an unknown failure code', async () => {
    mockPost.mockResolvedValue(
      discoverResponse({ error_code: 'something_new', error: 'odd answer' }),
    )
    renderField({ data: formData({ issuer_url: 'https://id.example.com' }) })
    await screen.findByRole('alert')
    expect(screen.getByRole('alert')).toHaveTextContent('odd answer')
  })

  it('adds and removes superuser groups', async () => {
    const onChange = renderField()
    await screen.findByText(REDIRECT_URI)
    const input = screen.getByPlaceholderText('Type a group name, press Enter to add…')
    fireEvent.change(input, { target: { value: 'admins' } })
    fireEvent.keyDown(input, { key: 'Enter' })
    fireEvent.change(input, { target: { value: 'owners' } })
    fireEvent.keyDown(input, { key: 'Enter' })
    const latest = onChange.mock.calls.at(-1)?.[0] as { auth: { oidc: OidcSetupValue } }
    expect(latest.auth.oidc.superuser_groups).toEqual(['admins', 'owners'])
    fireEvent.click(screen.getByRole('button', { name: 'Remove admins' }))
    const after = onChange.mock.calls.at(-1)?.[0] as { auth: { oidc: OidcSetupValue } }
    expect(after.auth.oidc.superuser_groups).toEqual(['owners'])
  })

  it('copies the redirect URL to the clipboard', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    renderField()
    await screen.findByText(REDIRECT_URI)
    const buttons = screen.getAllByRole('button', { name: 'Copy' })
    fireEvent.click(buttons[1] as HTMLElement)
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(REDIRECT_URI))
    await screen.findByText('Copied')
  })

  it('shows server-side errors beside their field', async () => {
    renderField({
      data: formData({ enabled: true, client_id: '' }),
      extraErrors: {
        auth: { oidc: { client_id: { __errors: ['Value error, client_id is required'] } } },
      },
    })
    await screen.findByText(REDIRECT_URI)
    expect(screen.getByText('Value error, client_id is required')).toBeInTheDocument()
  })

  it('states the rule for withdrawing password sign-in and shows the server refusal under the switch', async () => {
    const refusal =
      'no superuser can sign in with single sign-on yet; link your account from the Account settings page first'
    renderField({
      data: formData({ allow_password_login: false }),
      extraErrors: { auth: { oidc: { allow_password_login: { __errors: [refusal] } } } },
    })
    await screen.findByText(REDIRECT_URI)
    expect(
      screen.getByText(
        'A superuser must be linked to the provider before password sign-in can be turned off.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByText(refusal)).toBeInTheDocument()
  })

  it('describes password sign-in plainly while it is allowed', async () => {
    renderField()
    await screen.findByText(REDIRECT_URI)
    expect(
      screen.getByText('Keep the username and password form on the sign-in page.'),
    ).toBeInTheDocument()
    expect(screen.queryByText(/must be linked to the provider/)).not.toBeInTheDocument()
  })
})
