import type { AuthSession } from '../types/auth'

const AUTH_STORAGE_KEY = 'enterprise-rag-auth-session'

export function saveAuthSession(session: AuthSession): void {
  // 当前阶段使用 sessionStorage，关闭标签页后自动清理 Token。
  // 生产环境后续升级为后端签发 HttpOnly Cookie。
  sessionStorage.setItem(AUTH_STORAGE_KEY, JSON.stringify(session))
}

export function loadAuthSession(): AuthSession | null {
  const storedValue = sessionStorage.getItem(AUTH_STORAGE_KEY)

  if (!storedValue) {
    return null
  }

  try {
    const parsed = JSON.parse(storedValue) as Partial<AuthSession>

    if (!parsed.accessToken || !parsed.user) {
      clearAuthSession()
      return null
    }

    return parsed as AuthSession
  } catch {
    clearAuthSession()
    return null
  }
}

export function clearAuthSession(): void {
  sessionStorage.removeItem(AUTH_STORAGE_KEY)
}
