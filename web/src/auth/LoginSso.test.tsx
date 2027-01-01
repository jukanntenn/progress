import { describe, expect, it, beforeAll, beforeEach, vi } from 'vitest'
import { StrictMode } from 'react'
import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Routes, Route, useLocation } from 'react-router'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import i18n from 'i18next'
import { initReactI18next } from 'react-i18next'
import en from '@/i18n/en.json'

const { mockPost, mockGet, mockUseQuery } = vi.hoisted(() => ({
  mockPost: vi.fn(),
  mockGet: vi.fn(),
  mockUseQuery: vi.fn(),
}))
vi.mock('@/api/client', () => ({
  fetchClient: { POST: mockPost, GET: mockGet },
  $api: { useQuery: mockUseQuery },
}))

import { AuthProvider } from './AuthContext'
import LoginPage from './LoginPage'
import LoginCallbackPage from './LoginCallbackPage'
import { TOKEN_STORAGE_KEY } from './useAuth'

const USER = {
  id: 1,
  username: 'alice',
  email: '',
  is_active: true,
  is_superuser: false,
  display_name: 'Alice Example',
  avatar_url: '',
  has_password: false,
  oidc_issuer: 'https://id.example.com',
}

function okResponse<T>(data: T) {
  return { data, response: { ok: true } as Response }
}

function providers(passwordEnabled: boolean, oidc: object | null) {
  return {
    data: {
      password: { enabled: passwordEnabled },
      oidc,
    },
    isPending: false,
  }
}

const POCKET_ID = {
  name: 'Pocket ID',
  kind: 'pocket-id',
  start_url: 'http://test/api/v1/auth/oidc/start',
}

function WhereAmI() {
  const location = useLocation()
  return <div data-testid="location">{`${location.pathname}${location.search}`}</div>
}

function renderAt(path: string, { authenticated = false }: { authenticated?: boolean } = {}) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  if (authenticated) localStorage.setItem(TOKEN_STORAGE_KEY, 'stored-token')
  return render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={[path]}>
          <AuthProvider>
            <WhereAmI />
            <Routes>
              <Route path="/login" element={<LoginPage />} />
              <Route path="/login/callback" element={<LoginCallbackPage />} />
              <Route path="/reports/12" element={<div>Report twelve</div>} />
              <Route path="/reports" element={<div>Reports list</div>} />
            </Routes>
          </AuthProvider>
        </MemoryRouter>
      </QueryClientProvider>
    </StrictMode>,
  )
}

beforeAll(async () => {
  if (!i18n.isInitialized) {
    await i18n.use(initReactI18next).init({
      resources: { en: { translation: en } },
      lng: 'en',
      fallbackLng: 'en',
      interpolation: { escapeValue: false },
    })
  } else {
    await i18n.changeLanguage('en')
  }
})

beforeEach(() => {
  mockPost.mockReset()
  mockGet.mockReset()
  mockUseQuery.mockReset().mockImplementation(() => providers(true, null))
  localStorage.clear()
  window.location.hash = ''
})

describe('LoginPage with single sign-on', () => {
  it('offers the provider above the password form and carries the intended page in the link', async () => {
    mockUseQuery.mockImplementation(() => providers(true, POCKET_ID))
    renderAt('/login?returnTo=%2Freports%2F12%3Ftab%3Dfull')
    const sso = await screen.findByRole('link', { name: 'Continue with Pocket ID' })
    expect(sso).toHaveAttribute(
      'href',
      'http://test/api/v1/auth/oidc/start?return_to=%2Freports%2F12%3Ftab%3Dfull',
    )
    expect(screen.getByLabelText(/username/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Sign in' })).toBeInTheDocument()
    expect(screen.getByText('or sign in with a password')).toBeInTheDocument()
  })

  it('takes the intended page from the router state when there is no query', async () => {
    mockUseQuery.mockImplementation(() => providers(true, POCKET_ID))
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter
          initialEntries={[
            { pathname: '/login', state: { from: { pathname: '/reports/7', search: '?x=1' } } },
          ]}
        >
          <AuthProvider>
            <LoginPage />
          </AuthProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
    const sso = await screen.findByRole('link', { name: 'Continue with Pocket ID' })
    expect(sso).toHaveAttribute(
      'href',
      'http://test/api/v1/auth/oidc/start?return_to=%2Freports%2F7%3Fx%3D1',
    )
  })

  it('refuses an off-site intended page', async () => {
    mockUseQuery.mockImplementation(() => providers(true, POCKET_ID))
    renderAt('/login?returnTo=%2F%2Fevil.example%2F')
    const sso = await screen.findByRole('link', { name: 'Continue with Pocket ID' })
    expect(sso).toHaveAttribute('href', 'http://test/api/v1/auth/oidc/start?return_to=%2Freports')
  })

  it('shows only the provider button once password sign-in is withdrawn', async () => {
    mockUseQuery.mockImplementation(() => providers(false, POCKET_ID))
    renderAt('/login')
    await screen.findByRole('link', { name: 'Continue with Pocket ID' })
    expect(screen.queryByLabelText(/username/i)).not.toBeInTheDocument()
    expect(
      screen.getByText('Password sign-in is turned off for this instance.'),
    ).toBeInTheDocument()
  })

  it('falls back to the password form when the providers request fails', async () => {
    mockUseQuery.mockImplementation(() => ({
      data: undefined,
      isPending: false,
      error: new Error('down'),
    }))
    renderAt('/login')
    await screen.findByLabelText(/username/i)
    expect(screen.queryByRole('link', { name: /continue with/i })).not.toBeInTheDocument()
  })

  it('explains why a provider sign-in came back', async () => {
    renderAt('/login?error=sign_in_refused')
    await screen.findByRole('alert')
    expect(screen.getByRole('alert')).toHaveTextContent('No account is linked to this identity yet')
  })

  it('ignores an off-site returnTo path in the query', async () => {
    mockUseQuery.mockImplementation(() => providers(true, POCKET_ID))
    renderAt('/login?returnTo=https%3A%2F%2Fevil.example')
    const sso = await screen.findByRole('link', { name: 'Continue with Pocket ID' })
    expect(sso.getAttribute('href')).toContain('return_to=%2Freports')
  })
})

describe('LoginCallbackPage', () => {
  it('swaps the code for tokens once, even under StrictMode, and lands on the intended page', async () => {
    mockPost.mockResolvedValue(
      okResponse({
        access_token: 'at',
        refresh_token: 'rt',
        token_type: 'bearer',
        return_to: '/reports/12',
      }),
    )
    mockGet.mockResolvedValue(okResponse(USER))
    window.location.hash = '#code=hand-off-1'
    renderAt('/login/callback')
    await waitFor(() => expect(screen.getByText('Report twelve')).toBeInTheDocument())
    expect(mockPost).toHaveBeenCalledTimes(1)
    expect(mockPost).toHaveBeenCalledWith('/api/v1/auth/oidc/token', {
      body: { code: 'hand-off-1' },
    })
    expect(localStorage.getItem(TOKEN_STORAGE_KEY)).toBe('at')
    expect(window.location.hash).toBe('')
    expect(screen.getByTestId('location')).toHaveTextContent('/reports/12')
  })

  it('sends the browser back to the sign-in page when the code is refused', async () => {
    mockPost.mockResolvedValue({
      data: undefined,
      error: { error: { code: 'client_error', message: 'expired', details: {} } },
      response: { ok: false, status: 401 } as Response,
    })
    window.location.hash = '#code=stale'
    renderAt('/login/callback')
    await waitFor(() =>
      expect(screen.getByTestId('location')).toHaveTextContent('/login?error=code_invalid'),
    )
    expect(screen.getByRole('alert')).toHaveTextContent('sign-in hand-off expired')
    expect(localStorage.getItem(TOKEN_STORAGE_KEY)).toBeNull()
  })

  it('goes straight to sign-in when no code was handed over', async () => {
    renderAt('/login/callback')
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/login'))
    expect(mockPost).not.toHaveBeenCalled()
  })
})
