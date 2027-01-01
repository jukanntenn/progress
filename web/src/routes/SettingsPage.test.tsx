import { describe, expect, it, beforeEach, vi } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { I18nextProvider } from 'react-i18next'
import i18n from '@/i18n'
import { ToastProvider } from '@/components/providers/ToastProvider'

const { mockUser, mockRefresh, mockUseQuery, mockUseMutation, mockPost, mutateMock } = vi.hoisted(
  () => ({
    mockUser: vi.fn(),
    mockRefresh: vi.fn(),
    mockUseQuery: vi.fn(),
    mockUseMutation: vi.fn(),
    mockPost: vi.fn(),
    mutateMock: vi.fn(),
  }),
)

vi.mock('@/auth/useAuth', () => ({
  useAuth: () => ({ user: mockUser(), refreshUser: mockRefresh }),
}))

vi.mock('@/api/client', () => ({
  fetchClient: { POST: mockPost },
  $api: { useQuery: mockUseQuery, useMutation: mockUseMutation },
}))

import SettingsPage from './SettingsPage'

const POCKET_ID = {
  name: 'Pocket ID',
  kind: 'pocket-id',
  start_url: 'http://test/api/v1/auth/oidc/start',
}

function user(overrides: object = {}) {
  return {
    id: 1,
    username: 'alice',
    email: 'alice@example.com',
    is_active: true,
    is_superuser: false,
    display_name: 'Alice Example',
    avatar_url: '',
    has_password: true,
    oidc_issuer: 'https://id.example.com',
    ...overrides,
  }
}

function renderPage(path = '/settings/account', providers: object | null = POCKET_ID) {
  mockUseQuery.mockReturnValue({ data: { password: { enabled: true }, oidc: providers } })
  return render(
    <I18nextProvider i18n={i18n}>
      <ToastProvider>
        <MemoryRouter initialEntries={[path]}>
          <SettingsPage />
        </MemoryRouter>
      </ToastProvider>
    </I18nextProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  mockRefresh.mockResolvedValue(undefined)
  mockUseMutation.mockImplementation(() => ({ mutate: mutateMock, isPending: false }))
  mockPost.mockResolvedValue({ response: { ok: true } as Response, data: {} })
})

describe('SettingsPage identity card', () => {
  it('names the linked provider and lets an account with a password unlink', async () => {
    mockUser.mockReturnValue(user())
    renderPage()
    await screen.findByText('Linked to Pocket ID')
    const unlink = screen.getByRole('button', { name: 'Unlink' })
    expect(unlink).toBeEnabled()
    fireEvent.click(unlink)
    expect(mutateMock).toHaveBeenCalledTimes(1)
    expect(mockUseMutation).toHaveBeenCalledWith('delete', '/api/v1/auth/oidc/identity')
    mutateMock.mock.calls[0]?.[1]?.onSuccess()
    expect(mockRefresh).toHaveBeenCalled()
    await screen.findByText('The provider identity was unlinked.')
  })

  it('keeps a single sign-on account linked until it has a password', async () => {
    mockUser.mockReturnValue(user({ has_password: false }))
    renderPage()
    await screen.findByText('Linked to Pocket ID')
    expect(screen.getByRole('button', { name: 'Unlink' })).toBeDisabled()
    expect(
      screen.getByText(
        'This account has no password, so its identity stays linked until you set one below.',
      ),
    ).toBeInTheDocument()
  })

  it('offers to link the configured provider', async () => {
    mockUser.mockReturnValue(user({ oidc_issuer: null }))
    renderPage()
    const link = await screen.findByRole('button', { name: 'Link Pocket ID account' })
    fireEvent.click(link)
    expect(mutateMock).toHaveBeenCalledTimes(1)
    expect(mockUseMutation).toHaveBeenCalledWith('post', '/api/v1/auth/oidc/link')
  })

  it('says when no provider is configured', async () => {
    mockUser.mockReturnValue(user({ oidc_issuer: null }))
    renderPage('/settings/account', null)
    await screen.findByText('Single sign-on is not configured on this instance.')
    expect(screen.queryByRole('button', { name: /link/i })).not.toBeInTheDocument()
  })

  it('confirms a finished link and clears the query', async () => {
    mockUser.mockReturnValue(user())
    renderPage('/settings/account?link=ok')
    await screen.findByText('Your account is linked to Pocket ID.')
  })

  it('explains a failed link', async () => {
    mockUser.mockReturnValue(user({ oidc_issuer: null }))
    renderPage('/settings/account?link_error=identity_in_use')
    await screen.findByText('This identity is already linked to another account.')
  })
})

describe('SettingsPage password form', () => {
  it('asks for the current password of an account that has one', async () => {
    mockUser.mockReturnValue(user())
    renderPage('/settings/account', null)
    await screen.findByLabelText('Current Password')
    expect(screen.queryByText('Set a password')).not.toBeInTheDocument()
  })

  it('lets a single sign-on account set its first password without a current one', async () => {
    mockUser.mockReturnValue(user({ has_password: false }))
    renderPage('/settings/account', null)
    expect((await screen.findAllByText('Set a password')).length).toBeGreaterThan(0)
    expect(screen.queryByLabelText('Current Password')).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('New Password'), {
      target: { value: 'alice-password-123' },
    })
    fireEvent.change(screen.getByLabelText('Confirm New Password'), {
      target: { value: 'alice-password-123' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Change Password' }))
    await waitFor(() =>
      expect(mockPost).toHaveBeenCalledWith('/api/v1/auth/change-password', {
        body: { current_password: '', new_password: 'alice-password-123' },
      }),
    )
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled())
  })
})
