export type AssignableRole =
  | 'employee'
  | 'uploader'
  | 'department_admin'
  | 'knowledge_admin'

export interface ManagedUser {
  user_id: string
  username: string
  tenant_id: string
  department_id: string
  role: string
  is_active: boolean
  created_at: string
  updated_at: string
}

export interface UserListResponse {
  items: ManagedUser[]
  total: number
  offset: number
  limit: number
}

export interface UserCreateRequest {
  username: string
  password: string
  department_id: string
  role: AssignableRole
}
