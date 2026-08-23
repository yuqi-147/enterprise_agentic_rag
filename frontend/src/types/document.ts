export type DocumentVisibility = 'department' | 'restricted' | 'internal'

export interface DocumentListItem {
  document_id: string
  filename: string
  content_type: string | null
  size: number
  tenant_id: string
  department_id: string
  owner_id: string | null
  visibility: DocumentVisibility
  allowed_department_ids: string[]
  status: string
  chunk_count: number
  error_message: string | null
  can_manage: boolean
  created_at: string
  updated_at: string
}

export interface DocumentListResponse {
  items: DocumentListItem[]
  total: number
  offset: number
  limit: number
}

export interface DocumentUploadResponse {
  document_id: string
  job_id?: string
  filename: string
  content_type: string | null
  size: number
  status: 'uploaded' | 'processing' | 'indexed'
  chunk_count: number
  department_id: string
  visibility: DocumentVisibility
  allowed_department_ids: string[]
}

export type DocumentIndexStage =
  | 'saving'
  | 'parsing'
  | 'splitting'
  | 'embedding'
  | 'vector_storing'

export interface DocumentIndexJobResponse {
  job_id: string
  document_id: string
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'
  stage: DocumentIndexStage | null
  progress: number
  retry_count: number
  error_message: string | null
  started_at: string | null
  finished_at: string | null
  created_at: string
  updated_at: string
}
