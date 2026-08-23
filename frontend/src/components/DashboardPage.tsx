import {
  type FormEvent,
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
  useEffect,
  useRef,
  useState,
} from 'react'

import {
  deleteConversation,
  getConversationHistory,
  getConversations,
  streamChat,
} from '../lib/api'
import { DocumentManager } from './DocumentManager'
import { UserManager } from './UserManager'
import type { AuthenticatedUser } from '../types/auth'
import type {
  ChatCitation,
  ChatStreamEvent,
  ChatStreamPayload,
  ChatWebSource,
} from '../types/chat'
import type { ConversationSummary } from '../types/conversation'

interface DashboardPageProps {
  accessToken: string
  user: AuthenticatedUser
  onLogout: () => void
}

interface ConversationMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  citations: ChatCitation[]
  webSources: ChatWebSource[]
  usedTools: string[]
  isStreaming?: boolean
  error?: string
}

interface ActivityItem {
  id: string
  label: string
  kind: 'thinking' | 'knowledge' | 'web' | 'done'
}

const roleLabels: Record<string, string> = {
  tenant_admin: '租户管理员',
  knowledge_admin: '知识库管理员',
  department_admin: '部门管理员',
  uploader: '文档上传者',
  employee: '企业员工',
}

function createId(prefix: string) {
  const suffix = typeof crypto !== 'undefined' && crypto.randomUUID
    ? crypto.randomUUID()
    : Math.random().toString(36).slice(2)
  return prefix + '-' + suffix
}

function createConversationId() {
  return 'web-' + new Date().toISOString().replace(/[:.]/g, '-')
}

function getConversationTitle(messages: ConversationMessage[]) {
  const firstQuestion = messages.find((message) => message.role === 'user')
  if (!firstQuestion) return '新对话'
  return firstQuestion.content.length > 24
    ? firstQuestion.content.slice(0, 24) + '…'
    : firstQuestion.content
}

function formatConversationTime(value: string) {
  return new Intl.DateTimeFormat('zh-CN', {
    hour: '2-digit',
    minute: '2-digit',
  }).format(new Date(value))
}

function renderInline(
  text: string,
  citations: ChatCitation[] = [],
  onCitationClick?: (citation: ChatCitation, index: number) => void,
): ReactNode[] {
  const tokens = text.split(/(\*\*[^*]+\*\*|\[[^\]]+\]\(https?:\/\/[^)]+\)|【(?:引用|citation)\s*:\s*[^】]+】)/gi)

  return tokens.map((token, index) => {
    if (token.startsWith('**') && token.endsWith('**')) {
      return <strong key={index}>{token.slice(2, -2)}</strong>
    }

    const linkMatch = token.match(/^\[([^\]]+)\]\((https?:\/\/[^)]+)\)$/)
    if (linkMatch) {
      return (
        <a key={index} href={linkMatch[2]} target="_blank" rel="noreferrer">
          {linkMatch[1]}
        </a>
      )
    }

    const citationMatch = token.match(/^【(?:引用|citation)\s*:\s*([^】]+)】$/i)
    if (citationMatch) {
      const citationIndex = citations.findIndex(
        (citation) => citation.chunk_id === citationMatch[1].trim(),
      )
      if (citationIndex < 0) return null

      const citation = citations[citationIndex]
      return (
        <button
          className="answer-citation"
          type="button"
          key={index}
          onClick={() => onCitationClick?.(citation, citationIndex)}
          aria-label={'查看引用 ' + (citationIndex + 1) + ' 的证据'}
        >
          【{citationIndex + 1}】
        </button>
      )
    }

    return token
  })
}

function AnswerContent({
  content,
  citations,
  onCitationClick,
}: {
  content: string
  citations: ChatCitation[]
  onCitationClick: (citation: ChatCitation, index: number) => void
}) {
  // 后端保留稳定的 Chunk ID 标记，前端根据结构化引用渲染为可点击的论文式序号。
  const displayContent = content
    .replace(/\[[^\]]+\.(?:pdf|docx|md)(?:\s*[,，][^\]]+)?\]/gi, '')
    .replace(/[ \t]+([，。；：])/g, '$1')

  return (
    <div className="answer-content">
      {displayContent.split('\n').map((line, index) => {
        const trimmed = line.trim()
        if (!trimmed) return <span className="answer-spacer" key={index} />
        if (trimmed === '---') return <hr key={index} />
        if (trimmed.startsWith('### ')) {
          return <h4 key={index}>{renderInline(trimmed.slice(4), citations, onCitationClick)}</h4>
        }
        if (trimmed.startsWith('## ')) {
          return <h3 key={index}>{renderInline(trimmed.slice(3), citations, onCitationClick)}</h3>
        }
        if (/^[-*]\s/.test(trimmed)) {
          return <p className="answer-list-item" key={index}>{renderInline(trimmed.slice(2), citations, onCitationClick)}</p>
        }
        return <p key={index}>{renderInline(line, citations, onCitationClick)}</p>
      })}
    </div>
  )
}

function toolLabel(tool: string) {
  const labels: Record<string, string> = {
    knowledge_search: '企业知识库',
    web_search: '联网搜索',
    calculator: '计算器',
  }
  return labels[tool] ?? tool
}

export function DashboardPage({ accessToken, user, onLogout }: DashboardPageProps) {
  const [activeView, setActiveView] = useState<'chat' | 'documents' | 'users'>('chat')
  const [conversationId, setConversationId] = useState(createConversationId)
  const [savedConversations, setSavedConversations] = useState<ConversationSummary[]>([])
  const [isHistoryOpen, setIsHistoryOpen] = useState(false)
  const [isHistoryLoading, setIsHistoryLoading] = useState(false)
  const [messages, setMessages] = useState<ConversationMessage[]>([])
  const [input, setInput] = useState('')
  const [searchScope, setSearchScope] = useState<'auto' | 'knowledge_base'>('auto')
  const [isStreaming, setIsStreaming] = useState(false)
  const [statusText, setStatusText] = useState('Agent 已就绪')
  const [activity, setActivity] = useState<ActivityItem[]>([])
  const [selectedEvidence, setSelectedEvidence] = useState<ConversationMessage | null>(null)
  const [selectedCitation, setSelectedCitation] = useState<{
    citation: ChatCitation
    index: number
  } | null>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const messageEndRef = useRef<HTMLDivElement>(null)
  const abortControllerRef = useRef<AbortController | null>(null)
  const roleLabel = roleLabels[user.role] ?? user.role
  const canManageDocuments = ['tenant_admin', 'knowledge_admin', 'department_admin'].includes(user.role)
  const canManageUsers = user.role === 'tenant_admin'
  const latestAssistant = [...messages].reverse().find((message) => message.role === 'assistant')
  const conversationItems: ConversationSummary[] = [
    {
      conversation_id: conversationId,
      title: getConversationTitle(messages),
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
      message_count: messages.length,
    },
    ...savedConversations.filter((item) => item.conversation_id !== conversationId),
  ]

  useEffect(() => {
    messageEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [messages, statusText])

  useEffect(() => {
    void refreshConversationList()
  }, [accessToken])

  async function refreshConversationList() {
    try {
      const response = await getConversations(accessToken)
      setSavedConversations(response.items)
    } catch {
      // 会话抽屉失败不影响主对话；下次打开或完成回答时会自动重试。
    }
  }

  function updateAssistant(
    assistantId: string,
    update: (message: ConversationMessage) => ConversationMessage,
  ) {
    setMessages((current) => current.map((message) => (
      message.id === assistantId ? update(message) : message
    )))
  }

  function addActivity(label: string, kind: ActivityItem['kind']) {
    setActivity((current) => [
      ...current.filter((item) => item.label !== label),
      { id: createId('activity'), label, kind },
    ].slice(-4))
  }

  function handleStreamEvent(
    assistantId: string,
    event: ChatStreamEvent,
    payload: ChatStreamPayload,
  ) {
    if (event === 'status') {
      const label = payload.message ?? '正在处理'
      setStatusText(label)

      if (payload.stage === 'agent_start') addActivity(label, 'thinking')
      if (payload.stage === 'knowledge_retrieved') {
        addActivity(label, 'knowledge')
        updateAssistant(assistantId, (message) => ({
          ...message,
          usedTools: [...new Set([...message.usedTools, 'knowledge_search'])],
        }))
      }
      if (payload.stage === 'web_searched') {
        addActivity(label, 'web')
        updateAssistant(assistantId, (message) => ({
          ...message,
          usedTools: [...new Set([...message.usedTools, 'web_search'])],
        }))
      }
      return
    }

    if (event === 'token' && payload.content) {
      setStatusText('正在组织回答')
      updateAssistant(assistantId, (message) => ({
        ...message,
        content: message.content + payload.content,
      }))
      return
    }

    if (event === 'citations' && Array.isArray(payload.items)) {
      updateAssistant(assistantId, (message) => ({
        ...message,
        citations: payload.items as ChatCitation[],
      }))
      return
    }

    if (event === 'web_sources' && Array.isArray(payload.items)) {
      updateAssistant(assistantId, (message) => ({
        ...message,
        webSources: payload.items as ChatWebSource[],
      }))
      return
    }

    if (event === 'done') {
      setStatusText('回答完成')
      addActivity('回答已生成', 'done')
      updateAssistant(assistantId, (message) => ({ ...message, isStreaming: false }))
      void refreshConversationList()
      return
    }

    if (event === 'error') {
      throw new Error(payload.detail || payload.message || '智能问答执行失败')
    }
  }

  async function sendMessage(messageOverride?: string) {
    const question = (messageOverride ?? input).trim()
    if (!question || isStreaming) return

    const userMessage: ConversationMessage = {
      id: createId('user'),
      role: 'user',
      content: question,
      citations: [],
      webSources: [],
      usedTools: [],
    }
    const assistantMessage: ConversationMessage = {
      id: createId('assistant'),
      role: 'assistant',
      content: '',
      citations: [],
      webSources: [],
      usedTools: [],
      isStreaming: true,
    }

    setMessages((current) => [...current, userMessage, assistantMessage])
    setInput('')
    setActivity([])
    setIsStreaming(true)
    setStatusText('正在连接 Agent')

    const controller = new AbortController()
    abortControllerRef.current = controller

    try {
      await streamChat({
        accessToken,
        requestBody: {
          message: question,
          conversation_id: conversationId,
          search_scope: searchScope,
        },
        signal: controller.signal,
        onEvent: (event, payload) => handleStreamEvent(assistantMessage.id, event, payload),
      })
    } catch (error) {
      if (controller.signal.aborted) {
        setStatusText('已停止生成')
        updateAssistant(assistantMessage.id, (message) => ({
          ...message,
          isStreaming: false,
          error: '回答生成已停止。',
        }))
      } else {
        const errorMessage = error instanceof Error ? error.message : '请求失败，请稍后重试。'
        setStatusText('本次请求失败')
        updateAssistant(assistantMessage.id, (message) => ({
          ...message,
          isStreaming: false,
          error: errorMessage,
        }))
      }
    } finally {
      abortControllerRef.current = null
      setIsStreaming(false)
    }
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault()
    void sendMessage()
  }

  function handleComposerKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      void sendMessage()
    }
  }

  function startNewConversation() {
    abortControllerRef.current?.abort()
    setConversationId(createConversationId())
    setMessages([])
    setActivity([])
    setStatusText('Agent 已就绪')
    setInput('')
    setIsHistoryOpen(false)
    window.setTimeout(() => textareaRef.current?.focus(), 0)
  }

  async function switchConversation(targetId: string) {
    if (targetId === conversationId) {
      setIsHistoryOpen(false)
      return
    }

    abortControllerRef.current?.abort()
    setIsHistoryLoading(true)

    try {
      const response = await getConversationHistory(accessToken, targetId)
      setConversationId(response.conversation_id)
      setMessages(response.messages.map((message) => ({
        id: message.message_id,
        role: message.role,
        content: message.content,
        citations: message.citations,
        webSources: message.web_sources,
        usedTools: message.used_tools,
      })))
      setActivity([])
      setStatusText('已恢复历史会话')
      setInput('')
      setIsHistoryOpen(false)
      setActiveView('chat')
    } catch (error) {
      setStatusText(error instanceof Error ? error.message : '读取会话历史失败')
    } finally {
      setIsHistoryLoading(false)
    }
  }

  async function removeConversation(
    event: MouseEvent<HTMLButtonElement>,
    targetId: string,
  ) {
    event.stopPropagation()
    if (!window.confirm('确定删除这段会话及其历史消息吗？此操作无法恢复。')) return

    try {
      await deleteConversation(accessToken, targetId)
      setSavedConversations((current) => current.filter(
        (item) => item.conversation_id !== targetId,
      ))
      if (targetId === conversationId) startNewConversation()
    } catch (error) {
      setStatusText(error instanceof Error ? error.message : '删除会话失败')
    }
  }

  function openNewConversation() {
    setActiveView('chat')
    startNewConversation()
  }

  return (
    <main className="workspace-page">
      <aside className="workspace-sidebar">
        <div className="sidebar-brand" data-tooltip="知序工作台">
          <div className="mini-brand-mark" aria-hidden="true"><span /></div>
          <div className="brand-copy"><strong>知序</strong><small>Agentic RAG</small></div>
        </div>

        <button className="new-chat-button" type="button" onClick={openNewConversation} data-tooltip="新建对话">
          <span>＋</span><strong>新建对话</strong>
        </button>

        <nav aria-label="主要导航">
          <p>工作区</p>
          <button className={'nav-item ' + (activeView === 'chat' && !isHistoryOpen ? 'active' : '')} type="button" onClick={() => { setActiveView('chat'); setIsHistoryOpen(false) }} aria-current={activeView === 'chat' && !isHistoryOpen ? 'page' : undefined} data-tooltip="智能问答">
            <span>✦</span><strong>智能问答</strong><small>01</small>
          </button>
          <button className={'nav-item ' + (isHistoryOpen ? 'active' : '')} type="button" onClick={() => setIsHistoryOpen(true)} aria-current={isHistoryOpen ? 'page' : undefined} data-tooltip="会话记录">
            <span>◫</span><strong>会话记录</strong><small>{conversationItems.length}</small>
          </button>
          {canManageDocuments && (
            <button className={'nav-item ' + (activeView === 'documents' ? 'active' : '')} type="button" onClick={() => { setActiveView('documents'); setIsHistoryOpen(false) }} aria-current={activeView === 'documents' ? 'page' : undefined} data-tooltip="文档管理">
              <span>▤</span><strong>文档管理</strong><small>02</small>
            </button>
          )}
          {canManageUsers && (
            <button className={'nav-item ' + (activeView === 'users' ? 'active' : '')} type="button" onClick={() => { setActiveView('users'); setIsHistoryOpen(false) }} aria-current={activeView === 'users' ? 'page' : undefined} data-tooltip="用户与权限">
              <span>◎</span><strong>用户与权限</strong><small>03</small>
            </button>
          )}
        </nav>

        <div className="system-note">
          <span className="online-dot" />
          <div><strong>系统运行正常</strong><small>知识库与 Agent 服务在线</small></div>
        </div>

        <div className="sidebar-user">
          <div className="avatar" data-tooltip={user.username + ' · ' + roleLabel}>{user.username.slice(0, 1).toUpperCase()}</div>
          <div className="user-copy"><strong>{user.username}</strong><small>{user.department_id} · {roleLabel}</small></div>
          <button type="button" onClick={onLogout} aria-label="退出登录" title="退出登录" data-tooltip="退出登录">↗</button>
        </div>
      </aside>

      {isHistoryOpen && (
        <>
          <button className="conversation-drawer-backdrop" type="button" onClick={() => setIsHistoryOpen(false)} aria-label="关闭会话记录" />
          <aside className="conversation-drawer" aria-label="会话记录">
            <header><div><p className="eyebrow">CONVERSATIONS</p><h2>会话记录</h2></div><button type="button" onClick={() => setIsHistoryOpen(false)} aria-label="关闭会话记录">×</button></header>
            <button className="drawer-new-chat" type="button" onClick={startNewConversation}><span>＋</span><div><strong>开始新对话</strong><small>当前对话会保留在列表中</small></div></button>
            <div className="conversation-list">
              <p>永久历史 · {savedConversations.length}</p>
              {conversationItems.map((item) => (
                <div className="conversation-list-item" key={item.conversation_id}>
                  <button className={item.conversation_id === conversationId ? 'active' : ''} type="button" onClick={() => { void switchConversation(item.conversation_id) }} disabled={isHistoryLoading}>
                    <span>◫</span><div><strong>{item.title}</strong><small>{item.message_count} 条消息 · {formatConversationTime(item.updated_at)}</small></div>{item.conversation_id === conversationId && <i>当前</i>}
                  </button>
                  {savedConversations.some((saved) => saved.conversation_id === item.conversation_id) && (
                    <button className="conversation-delete-button" type="button" onClick={(event) => { void removeConversation(event, item.conversation_id) }} aria-label={'删除会话：' + item.title} title="删除会话">×</button>
                  )}
                </div>
              ))}
            </div>
            <footer><span>说明</span><p>会话标题、消息和结构化来源保存在当前用户的 PostgreSQL 历史中；删除后不会影响企业知识库文档。</p></footer>
          </aside>
        </>
      )}

      {activeView === 'users' ? (
        <UserManager accessToken={accessToken} currentUser={user} />
      ) : activeView === 'documents' ? (
        <DocumentManager accessToken={accessToken} user={user} />
      ) : (
      <section className="chat-shell">
        <header className="chat-header">
          <div>
            <p className="eyebrow">ENTERPRISE KNOWLEDGE AGENT</p>
            <h1>智能问答</h1>
          </div>
          <div className="header-meta">
            <span className="agent-state"><i />{statusText}</span>
            <span className="identity-badge">{user.tenant_id} / {user.department_id}</span>
          </div>
        </header>

        <div className="chat-layout">
          <section className="conversation-panel" aria-label="智能问答对话">
            <div className={'message-scroll ' + (messages.length === 0 ? 'empty' : '')}>
              {messages.length === 0 ? (
                <section className="chat-empty-state">
                  <div className="agent-orbit" aria-hidden="true"><span>知</span><i /><i /></div>
                  <p className="status-line"><span /> 权限感知知识 Agent</p>
                  <h2>让企业知识，成为<br /><em>可验证的答案。</em></h2>
                  <p className="empty-copy">
                    {searchScope === 'knowledge_base'
                      ? '我将只检索你有权限访问的企业知识库，并基于内部文档回答。'
                      : '我会自动判断知识库检索、联网搜索或计算工具，并在回答中保留可追溯来源。'}
                  </p>
                  <div className="empty-capabilities" aria-label="Agent 可用能力">
                    <span><i />企业知识库</span>
                    <span><i />联网搜索</span>
                    <span><i />精确计算</span>
                  </div>
                </section>
              ) : (
                <div className="message-list">
                  {messages.map((message) => (
                    <article className={'message-row ' + message.role} key={message.id}>
                      <div className="message-avatar" aria-hidden="true">
                        {message.role === 'user' ? user.username.slice(0, 1).toUpperCase() : '知'}
                      </div>
                      <div className="message-body">
                        <div className="message-author">
                          <strong>{message.role === 'user' ? user.username : '知序 Agent'}</strong>
                          {message.role === 'assistant' && <span>AI</span>}
                        </div>
                        {message.content ? <AnswerContent content={message.content} citations={message.citations} onCitationClick={(citation, index) => setSelectedCitation({ citation, index })} /> : message.isStreaming ? (
                          <div className="typing-indicator"><span /><span /><span /><small>{statusText}</small></div>
                        ) : null}
                        {message.error && <p className="message-error">{message.error}</p>}
                        {message.role === 'assistant' && (message.usedTools.length > 0 || message.citations.length > 0 || message.webSources.length > 0) && (
                          <div className="message-footnotes">
                            {message.usedTools.map((tool) => <span key={tool}>⌁ {toolLabel(tool)}</span>)}
                            {message.citations.length > 0 && <button type="button" onClick={() => setSelectedEvidence(message)}>▤ {message.citations.length} 个内部来源 <b>→</b></button>}
                            {message.webSources.length > 0 && <button type="button" onClick={() => setSelectedEvidence(message)}>◎ {message.webSources.length} 个网页来源 <b>→</b></button>}
                          </div>
                        )}
                      </div>
                    </article>
                  ))}
                  <div ref={messageEndRef} />
                </div>
              )}
            </div>

            <div className="composer-wrap">
              <div className="search-scope-control" role="group" aria-label="知识范围">
                <span>知识范围</span>
                <button
                  className={searchScope === 'auto' ? 'active' : ''}
                  type="button"
                  disabled={isStreaming}
                  onClick={() => setSearchScope('auto')}
                >
                  自动
                </button>
                <button
                  className={searchScope === 'knowledge_base' ? 'active' : ''}
                  type="button"
                  disabled={isStreaming}
                  onClick={() => setSearchScope('knowledge_base')}
                >
                  ▤ 企业知识库
                </button>
                <small>{searchScope === 'knowledge_base' ? '仅检索内部文档，不会联网' : '由 Agent 自动选择合适工具'}</small>
              </div>
              <form className="composer" onSubmit={handleSubmit}>
                <textarea
                  ref={textareaRef}
                  value={input}
                  onChange={(event) => setInput(event.target.value)}
                  onKeyDown={handleComposerKeyDown}
                  placeholder={searchScope === 'knowledge_base'
                    ? '查询企业制度、产品资料或项目文档…'
                    : '询问公司制度、项目资料，或搜索最新公开信息…'}
                  rows={1}
                  maxLength={5000}
                  aria-label="输入问题"
                  autoFocus
                />
                {isStreaming ? (
                  <button className="stop-button" type="button" onClick={() => abortControllerRef.current?.abort()} aria-label="停止生成">
                    <span />
                  </button>
                ) : (
                  <button className="send-button" type="submit" disabled={!input.trim()} aria-label="发送问题">↑</button>
                )}
              </form>
              <p>Enter 发送 · Shift + Enter 换行 · 回答可能存在误差，请结合引用核验</p>
            </div>
          </section>

          <aside className="context-panel">
            <div className="context-heading">
              <div><p className="eyebrow">EVIDENCE</p><h2>依据与过程</h2></div>
              <span>{(latestAssistant?.citations.length ?? 0) + (latestAssistant?.webSources.length ?? 0)}</span>
            </div>

            {activity.length > 0 && (
              <section className="activity-section">
                <h3>Agent 执行轨迹</h3>
                <div className="activity-list">
                  {activity.map((item) => (
                    <div key={item.id} className={'activity-item ' + item.kind}>
                      <i /><span>{item.label}</span><small>完成</small>
                    </div>
                  ))}
                </div>
              </section>
            )}

            {latestAssistant && latestAssistant.citations.length > 0 && (
              <section className="source-section">
                <h3>内部文档</h3>
                <div className="source-list">
                  {latestAssistant.citations.map((citation, index) => (
                    <article className="source-card" key={citation.chunk_id ?? index}>
                      <div className="source-index">{String(index + 1).padStart(2, '0')}</div>
                      <div>
                        <strong>{citation.filename ?? '未命名文档'}</strong>
                        <p>{citation.page_number ? '第 ' + citation.page_number + ' 页' : 'Markdown 文档'} · 相关度 {citation.score ? Math.round(citation.score * 100) + '%' : '—'}</p>
                      </div>
                    </article>
                  ))}
                </div>
              </section>
            )}

            {latestAssistant && latestAssistant.webSources.length > 0 && (
              <section className="source-section">
                <h3>网页来源</h3>
                <div className="source-list">
                  {latestAssistant.webSources.map((source, index) => (
                    <a className="source-card web" href={source.url} target="_blank" rel="noreferrer" key={source.url}>
                      <div className="source-index">{String(index + 1).padStart(2, '0')}</div>
                      <div><strong>{source.title}</strong><p>{source.published_date ?? new URL(source.url).hostname}</p></div>
                    </a>
                  ))}
                </div>
              </section>
            )}

            {!latestAssistant || (activity.length === 0 && latestAssistant.citations.length === 0 && latestAssistant.webSources.length === 0) ? (
              <div className="context-empty">
                <span>⌁</span>
                <h3>等待可信依据</h3>
                <p>Agent 调用工具后，检索轨迹、内部文档和网页来源会显示在这里。</p>
              </div>
            ) : null}

            <div className="conversation-code"><span>THREAD</span><code>{conversationId.slice(-19)}</code></div>
          </aside>
        </div>
      </section>
      )}

      {selectedEvidence && (
        <div className="modal-backdrop evidence-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setSelectedEvidence(null) }}>
          <section className="evidence-modal" role="dialog" aria-modal="true" aria-labelledby="evidence-title">
            <header>
              <div><p className="eyebrow">ANSWER EVIDENCE</p><h2 id="evidence-title">本次回答来源</h2><p>以下内容由检索工具返回，可用于核验回答。</p></div>
              <button type="button" onClick={() => setSelectedEvidence(null)} aria-label="关闭来源窗口">×</button>
            </header>
            <div className="evidence-modal-body">
              {selectedEvidence.citations.length > 0 && (
                <section><h3>内部文档 <span>{selectedEvidence.citations.length}</span></h3><div className="evidence-grid">
                  {selectedEvidence.citations.map((citation, index) => <article key={citation.chunk_id ?? index}><span>{String(index + 1).padStart(2, '0')}</span><div><strong>{citation.filename ?? '未命名文档'}</strong><p>{citation.page_number ? '第 ' + citation.page_number + ' 页' : 'Markdown 文档'} · 相关度 {citation.score ? Math.round(citation.score * 100) + '%' : '—'}</p><small>Chunk {citation.chunk_id?.slice(0, 8) ?? '—'}</small></div></article>)}
                </div></section>
              )}
              {selectedEvidence.webSources.length > 0 && (
                <section><h3>网页来源 <span>{selectedEvidence.webSources.length}</span></h3><div className="evidence-grid">
                  {selectedEvidence.webSources.map((source, index) => <a href={source.url} target="_blank" rel="noreferrer" key={source.url}><span>{String(index + 1).padStart(2, '0')}</span><div><strong>{source.title}</strong><p>{source.published_date ?? new URL(source.url).hostname}</p><small>打开原始网页 ↗</small></div></a>)}
                </div></section>
              )}
            </div>
          </section>
        </div>
      )}

      {selectedCitation && (
        <div className="modal-backdrop evidence-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setSelectedCitation(null) }}>
          <section className="evidence-modal citation-detail-modal" role="dialog" aria-modal="true" aria-labelledby="citation-title">
            <header>
              <div><p className="eyebrow">FACT EVIDENCE</p><h2 id="citation-title">引用【{selectedCitation.index + 1}】</h2><p>该标记只对应回答中的一个证据片段。</p></div>
              <button type="button" onClick={() => setSelectedCitation(null)} aria-label="关闭引用详情">×</button>
            </header>
            <div className="evidence-modal-body citation-detail-body">
              <dl className="citation-metadata">
                <div><dt>文档名称</dt><dd>{selectedCitation.citation.filename ?? '未命名文档'}</dd></div>
                <div><dt>页码</dt><dd>{selectedCitation.citation.page_number ? '第 ' + selectedCitation.citation.page_number + ' 页' : 'Markdown 文档'}</dd></div>
                <div><dt>相关度</dt><dd>{selectedCitation.citation.score == null ? '—' : Math.round(selectedCitation.citation.score * 100) + '%'}</dd></div>
                <div><dt>Chunk ID</dt><dd className="chunk-id">{selectedCitation.citation.chunk_id ?? '—'}</dd></div>
              </dl>
              <section className="citation-excerpt"><h3>原文片段</h3><blockquote>{selectedCitation.citation.excerpt ?? '该检索结果未提供可展示的原文片段。'}</blockquote></section>
            </div>
          </section>
        </div>
      )}
    </main>
  )
}
