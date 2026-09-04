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
  current_version_id: string | null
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
  version_id: string | null
  version_number: number | null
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

export interface DocumentVersionItem {
  version_id: string
  document_id: string
  version_number: number
  filename: string
  content_type: string | null
  size: number
  file_hash: string
  status: 'processing' | 'staged' | 'active' | 'failed' | 'archived' | 'pending'
  parser_version: string | null
  embedding_model_version: string | null
  chunk_count: number
  total_page_count: number
  reused_page_count: number
  rebuild_page_count: number
  error_message: string | null
  activated_at: string | null
  created_at: string
}

export interface DocumentVersionListResponse {
  document_id: string
  current_version_id: string | null
  items: DocumentVersionItem[]
}

export type DocumentIndexStage =
  | 'saving'
  | 'parsing'
  | 'splitting'
  | 'embedding'
  | 'vector_storing'
  | 'staging'
  | 'validating'
  | 'activating'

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
