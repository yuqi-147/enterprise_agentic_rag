import type { ChatCitation, ChatWebSource } from './chat'

/** 侧边栏展示的服务端会话摘要。 */
export interface ConversationSummary {
  conversation_id: string
  title: string
  created_at: string
  updated_at: string
  message_count: number
}

export interface ConversationListResponse {
  items: ConversationSummary[]
  total: number
  offset: number
  limit: number
}

/** 刷新页面后恢复聊天气泡与可点击来源所需的数据。 */
export interface ConversationHistoryMessage {
  message_id: string
  role: 'user' | 'assistant'
  content: string
  used_tools: string[]
  citations: ChatCitation[]
  web_sources: ChatWebSource[]
  created_at: string
}

export interface ConversationHistoryResponse {
  conversation_id: string
  title: string
  messages: ConversationHistoryMessage[]
}
