import { createContext, useContext } from 'react'

export interface AuthUser {
  id: number
  username: string
  email: string
  is_active: boolean
  is_superuser: boolean
  display_name: string
  avatar_url: string
  has_password: boolean
  oidc_issuer?: string | null
}

export interface SignInTokens {
  access_token: string
  refresh_token: string
}

export interface AuthContextValue {
  user: AuthUser | null
  token: string | null
  refreshToken: string | null
  isAuthenticated: boolean
  isLoading: boolean
  login: (username: string, password: string) => Promise<void>
  completeSignIn: (tokens: SignInTokens) => Promise<void>
  refreshUser: () => Promise<void>
  logout: () => void
}

export const AuthContext = createContext<AuthContextValue | null>(null)
export const TOKEN_STORAGE_KEY = 'progress.token'
export const REFRESH_TOKEN_STORAGE_KEY = 'progress.refreshToken'

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used within an AuthProvider')
  return ctx
}
