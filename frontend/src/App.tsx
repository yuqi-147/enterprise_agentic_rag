import { useEffect, useState } from 'react'

import './App.css'
import { DashboardPage } from './components/DashboardPage'
import { LoginPage } from './components/LoginPage'
import { getCurrentUser } from './lib/api'
import {
  clearAuthSession,
  loadAuthSession,
  saveAuthSession,
} from './lib/auth-session'
import type { AuthSession } from './types/auth'

type AuthStatus = 'checking' | 'authenticated' | 'anonymous'

function App() {
  const [session, setSession] = useState<AuthSession | null>(loadAuthSession)
  const [authStatus, setAuthStatus] = useState<AuthStatus>(
    session ? 'checking' : 'anonymous',
  )

  useEffect(() => {
    if (!session || authStatus !== 'checking') {
      return
    }

    let isCancelled = false

    getCurrentUser(session.accessToken)
      .then((user) => {
        if (isCancelled) return

        const verifiedSession = { ...session, user }
        saveAuthSession(verifiedSession)
        setSession(verifiedSession)
        setAuthStatus('authenticated')
      })
      .catch(() => {
        if (isCancelled) return

        clearAuthSession()
        setSession(null)
        setAuthStatus('anonymous')
      })

    return () => {
      isCancelled = true
    }
  }, [authStatus, session])

  function handleAuthenticated(nextSession: AuthSession) {
    saveAuthSession(nextSession)
    setSession(nextSession)
    setAuthStatus('authenticated')
  }

  function handleLogout() {
    clearAuthSession()
    setSession(null)
    setAuthStatus('anonymous')
  }

  if (authStatus === 'checking') {
    return (
      <main className="auth-loading" aria-live="polite">
        <div className="loading-mark"><span /><span /><span /></div>
        <p>正在验证企业身份…</p>
      </main>
    )
  }

  if (authStatus === 'authenticated' && session) {
    return (
      <DashboardPage
        accessToken={session.accessToken}
        user={session.user}
        onLogout={handleLogout}
      />
    )
  }

  return <LoginPage onAuthenticated={handleAuthenticated} />
}

export default App
