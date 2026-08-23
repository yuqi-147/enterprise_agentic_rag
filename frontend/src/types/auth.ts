export interface AuthenticatedUser {
  user_id: string
  username: string
  tenant_id: string
  department_id: string
  role: string
}

export interface LoginRequest {
  tenant_id: string
  username: string
  password: string
}

export interface TokenResponse {
  access_token: string
  token_type: string
  expires_in: number
  user: AuthenticatedUser
}

export interface AuthSession {
  accessToken: string
  expiresIn: number
  user: AuthenticatedUser
}
