export interface ChatCitation {
  filename: string | null
  page_number: number | null
  document_id: string | null
  chunk_id: string | null
  score: number | null
  excerpt: string | null
}

export interface ChatWebSource {
  title: string
  url: string
  snippet: string | null
  score: number | null
  published_date: string | null
}

export interface ChatRequest {
  message: string
  conversation_id: string
  search_scope: 'auto' | 'knowledge_base'
}

export type ChatStreamEvent =
  | 'status'
  | 'token'
  | 'citations'
  | 'web_sources'
  | 'done'
  | 'error'

export interface ChatStreamPayload {
  stage?: string
  message?: string
  content?: string
  detail?: string
  conversation_id?: string
  items?: ChatCitation[] | ChatWebSource[]
}
