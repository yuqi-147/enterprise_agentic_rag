import type {
  AuthenticatedUser,
  LoginRequest,
  TokenResponse,
} from '../types/auth'
import type {
  ChatRequest,
  ChatStreamEvent,
  ChatStreamPayload,
} from '../types/chat'
import type {
  DocumentListResponse,
  DocumentIndexJobResponse,
  DocumentUploadResponse,
  DocumentVersionListResponse,
  DocumentVisibility,
} from '../types/document'
import type {
  ManagedUser,
  UserCreateRequest,
  UserListResponse,
} from '../types/user'
import type {
  ConversationHistoryResponse,
  ConversationListResponse,
} from '../types/conversation'

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? '/api/v1'

export class ApiError extends Error {
  status: number

  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

function getErrorMessage(payload: unknown): string {
  if (!payload || typeof payload !== 'object') {
    return '请求失败，请稍后重试。'
  }

  const detail = (payload as { detail?: unknown }).detail

  if (typeof detail === 'string') {
    return detail
  }

  if (detail && typeof detail === 'object') {
    const message = (detail as { message?: unknown }).message
    if (typeof message === 'string') {
      return message
    }
  }

  return '请求失败，请稍后重试。'
}

async function request<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, options)
  const payload: unknown = await response.json().catch(() => null)

  if (!response.ok) {
    throw new ApiError(getErrorMessage(payload), response.status)
  }

  return payload as T
}

export function login(requestBody: LoginRequest): Promise<TokenResponse> {
  return request<TokenResponse>('/auth/login', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify(requestBody),
  })
}

export function getCurrentUser(
  accessToken: string,
): Promise<AuthenticatedUser> {
  return request<AuthenticatedUser>('/auth/me', {
    headers: {
      Authorization: `Bearer ${accessToken}`,
    },
  })
}

interface StreamChatOptions {
  accessToken: string
  requestBody: ChatRequest
  signal?: AbortSignal
  onEvent: (event: ChatStreamEvent, payload: ChatStreamPayload) => void
}

function parseSseBlock(
  block: string,
  onEvent: StreamChatOptions['onEvent'],
) {
  let eventName = ''
  const dataLines: string[] = []

  for (const line of block.split('\n')) {
    if (line.startsWith('event:')) {
      eventName = line.slice(6).trim()
    } else if (line.startsWith('data:')) {
      dataLines.push(line.slice(5).trimStart())
    }
  }

  if (!eventName || dataLines.length === 0) return

  const payload = JSON.parse(dataLines.join('\n')) as ChatStreamPayload
  onEvent(eventName as ChatStreamEvent, payload)
}

export async function streamChat({
  accessToken,
  requestBody,
  signal,
  onEvent,
}: StreamChatOptions): Promise<void> {
  const response = await fetch(API_BASE_URL + '/chat/stream', {
    method: 'POST',
    headers: {
      Authorization: 'Bearer ' + accessToken,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify(requestBody),
    signal,
  })

  if (!response.ok) {
    const payload: unknown = await response.json().catch(() => null)
    throw new ApiError(getErrorMessage(payload), response.status)
  }

  if (!response.body) {
    throw new ApiError('浏览器未收到流式响应。', response.status)
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  while (true) {
    const { done, value } = await reader.read()
    buffer += decoder.decode(value, { stream: !done }).replace(/\r\n/g, '\n')

    let boundary = buffer.indexOf('\n\n')
    while (boundary >= 0) {
      const block = buffer.slice(0, boundary).trim()
      buffer = buffer.slice(boundary + 2)
      if (block) parseSseBlock(block, onEvent)
      boundary = buffer.indexOf('\n\n')
    }

    if (done) break
  }

  if (buffer.trim()) {
    parseSseBlock(buffer.trim(), onEvent)
  }
}

export function getDocuments(
  accessToken: string,
  scope: 'managed' | 'accessible' = 'accessible',
  offset = 0,
  limit = 100,
): Promise<DocumentListResponse> {
  return request<DocumentListResponse>(
    '/documents?scope=' + scope + '&offset=' + offset + '&limit=' + limit,
    { headers: { Authorization: 'Bearer ' + accessToken } },
  )
}

interface UploadDocumentOptions {
  accessToken: string
  file: File
  visibility: DocumentVisibility
  allowedDepartmentIds: string
}

export function uploadDocument({
  accessToken,
  file,
  visibility,
  allowedDepartmentIds,
}: UploadDocumentOptions): Promise<DocumentUploadResponse> {
  const formData = new FormData()
  formData.append('file', file)
  formData.append('visibility', visibility)
  formData.append('allowed_department_ids', allowedDepartmentIds)

  return request<DocumentUploadResponse>('/documents/upload', {
    method: 'POST',
    headers: { Authorization: 'Bearer ' + accessToken },
    body: formData,
  })
}

export function uploadDocumentVersion({
  accessToken,
  documentId,
  file,
}: {
  accessToken: string
  documentId: string
  file: File
}): Promise<DocumentUploadResponse> {
  const formData = new FormData()
  formData.append('file', file)
  return request<DocumentUploadResponse>(
    '/documents/' + encodeURIComponent(documentId) + '/versions',
    {
      method: 'POST',
      headers: { Authorization: 'Bearer ' + accessToken },
      body: formData,
    },
  )
}

export function getDocumentVersions(
  accessToken: string,
  documentId: string,
): Promise<DocumentVersionListResponse> {
  return request<DocumentVersionListResponse>(
    '/documents/' + encodeURIComponent(documentId) + '/versions',
    { headers: { Authorization: 'Bearer ' + accessToken } },
  )
}

export function getDocumentIndexStatus(
  accessToken: string,
  documentId: string,
): Promise<DocumentIndexJobResponse> {
  return request<DocumentIndexJobResponse>(
    '/documents/' + encodeURIComponent(documentId) + '/index-status',
    { headers: { Authorization: 'Bearer ' + accessToken } },
  )
}

export function retryDocumentIndex(
  accessToken: string,
  documentId: string,
): Promise<DocumentIndexJobResponse> {
  return request<DocumentIndexJobResponse>(
    '/documents/' + encodeURIComponent(documentId) + '/retry-index',
    {
      method: 'POST',
      headers: { Authorization: 'Bearer ' + accessToken },
    },
  )
}

export function retryDocumentVersionIndex(
  accessToken: string,
  documentId: string,
  versionId: string,
): Promise<DocumentIndexJobResponse> {
  return request<DocumentIndexJobResponse>(
    '/documents/' + encodeURIComponent(documentId) + '/versions/'
      + encodeURIComponent(versionId) + '/retry-index',
    {
      method: 'POST',
      headers: { Authorization: 'Bearer ' + accessToken },
    },
  )
}

export function cancelDocumentIndex(
  accessToken: string,
  documentId: string,
): Promise<DocumentIndexJobResponse> {
  return request<DocumentIndexJobResponse>(
    '/documents/' + encodeURIComponent(documentId) + '/cancel-index',
    {
      method: 'POST',
      headers: { Authorization: 'Bearer ' + accessToken },
    },
  )
}

export function deleteDocument(
  accessToken: string,
  documentId: string,
): Promise<{ document_id: string; status: 'deleted' }> {
  return request('/documents/' + documentId, {
    method: 'DELETE',
    headers: { Authorization: 'Bearer ' + accessToken },
  })
}

export function getUsers(
  accessToken: string,
  offset = 0,
  limit = 100,
): Promise<UserListResponse> {
  return request<UserListResponse>(
    '/users?offset=' + offset + '&limit=' + limit,
    { headers: { Authorization: 'Bearer ' + accessToken } },
  )
}

export function createUser(
  accessToken: string,
  requestBody: UserCreateRequest,
): Promise<ManagedUser> {
  return request<ManagedUser>('/users', {
    method: 'POST',
    headers: {
      Authorization: 'Bearer ' + accessToken,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify(requestBody),
  })
}

export function updateUserStatus(
  accessToken: string,
  userId: string,
  isActive: boolean,
): Promise<ManagedUser> {
  return request<ManagedUser>('/users/' + userId + '/status', {
    method: 'PATCH',
    headers: {
      Authorization: 'Bearer ' + accessToken,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ is_active: isActive }),
  })
}

export function getConversations(
  accessToken: string,
  offset = 0,
  limit = 30,
): Promise<ConversationListResponse> {
  return request<ConversationListResponse>(
    '/conversations?offset=' + offset + '&limit=' + limit,
    { headers: { Authorization: 'Bearer ' + accessToken } },
  )
}

export function getConversationHistory(
  accessToken: string,
  conversationId: string,
): Promise<ConversationHistoryResponse> {
  return request<ConversationHistoryResponse>(
    '/conversations/' + encodeURIComponent(conversationId),
    { headers: { Authorization: 'Bearer ' + accessToken } },
  )
}

export function deleteConversation(
  accessToken: string,
  conversationId: string,
): Promise<{ conversation_id: string; status: 'deleted' }> {
  return request('/conversations/' + encodeURIComponent(conversationId), {
    method: 'DELETE',
    headers: { Authorization: 'Bearer ' + accessToken },
  })
}
