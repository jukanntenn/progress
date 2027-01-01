import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { fetchClient } from '@/api/client'
import {
  AuthContext,
  type AuthUser,
  type SignInTokens,
  TOKEN_STORAGE_KEY,
  REFRESH_TOKEN_STORAGE_KEY,
} from './useAuth'

function clearStoredTokens() {
  localStorage.removeItem(TOKEN_STORAGE_KEY)
  localStorage.removeItem(REFRESH_TOKEN_STORAGE_KEY)
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [token, setToken] = useState<string | null>(() =>
    typeof window === 'undefined' ? null : localStorage.getItem(TOKEN_STORAGE_KEY),
  )
  const [refreshToken, setRefreshToken] = useState<string | null>(() =>
    typeof window === 'undefined' ? null : localStorage.getItem(REFRESH_TOKEN_STORAGE_KEY),
  )
  const [user, setUser] = useState<AuthUser | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const loadedToken = useRef<string | null>(null)

  const completeSignIn = useCallback(async (tokens: SignInTokens) => {
    const { data, response, error } = await fetchClient.GET('/api/v1/auth/me', {
      headers: { Authorization: `Bearer ${tokens.access_token}` },
    })
    if (!response.ok || !data) {
      const envelope = error as { error?: { message?: string } } | undefined
      throw new Error(envelope?.error?.message ?? 'Failed to fetch user profile')
    }
    localStorage.setItem(TOKEN_STORAGE_KEY, tokens.access_token)
    localStorage.setItem(REFRESH_TOKEN_STORAGE_KEY, tokens.refresh_token)
    loadedToken.current = tokens.access_token
    setToken(tokens.access_token)
    setRefreshToken(tokens.refresh_token)
    setUser(data)
  }, [])

  const login = useCallback(
    async (username: string, password: string) => {
      const { data, response, error } = await fetchClient.POST('/api/v1/auth/login', {
        body: { username, password },
      })
      if (!response.ok || !data) {
        const envelope = error as { error?: { message?: string } } | undefined
        throw new Error(envelope?.error?.message ?? 'Login failed')
      }
      await completeSignIn({ access_token: data.access_token, refresh_token: data.refresh_token })
    },
    [completeSignIn],
  )

  const refreshUser = useCallback(async () => {
    if (!token) return
    const { data, response } = await fetchClient.GET('/api/v1/auth/me', {
      headers: { Authorization: `Bearer ${token}` },
    })
    if (response.ok && data) setUser(data)
  }, [token])

  const logout = useCallback(() => {
    clearStoredTokens()
    setToken(null)
    setRefreshToken(null)
    setUser(null)
  }, [])

  useEffect(() => {
    let cancelled = false
    async function loadUser() {
      if (!token) {
        setIsLoading(false)
        return
      }
      if (loadedToken.current === token) {
        setIsLoading(false)
        return
      }
      const { data, response } = await fetchClient.GET('/api/v1/auth/me', {
        headers: { Authorization: `Bearer ${token}` },
      })
      if (cancelled) return
      if (!response.ok || !data) {
        clearStoredTokens()
        setToken(null)
        setRefreshToken(null)
        setUser(null)
      } else {
        setUser(data)
      }
      setIsLoading(false)
    }
    void loadUser()
    return () => {
      cancelled = true
    }
  }, [token])

  useEffect(() => {
    const handler = () => {
      const newToken = localStorage.getItem(TOKEN_STORAGE_KEY)
      const newRefresh = localStorage.getItem(REFRESH_TOKEN_STORAGE_KEY)
      loadedToken.current = null
      setToken(newToken)
      setRefreshToken(newRefresh)
    }
    window.addEventListener('token-refreshed', handler)
    return () => window.removeEventListener('token-refreshed', handler)
  }, [])

  const value = useMemo(
    () => ({
      user,
      token,
      refreshToken,
      isAuthenticated: token !== null && user !== null,
      isLoading,
      login,
      completeSignIn,
      refreshUser,
      logout,
    }),
    [user, token, refreshToken, isLoading, login, completeSignIn, refreshUser, logout],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}
