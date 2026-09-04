import {
  type ChangeEvent,
  type DragEvent,
  type FormEvent,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react'

import {
  deleteDocument,
  cancelDocumentIndex,
  getDocumentIndexStatus,
  getDocumentVersions,
  getDocuments,
  retryDocumentIndex,
  retryDocumentVersionIndex,
  uploadDocument,
  uploadDocumentVersion,
} from '../lib/api'
import type { AuthenticatedUser } from '../types/auth'
import type {
  DocumentIndexJobResponse,
  DocumentListItem,
  DocumentVersionItem,
  DocumentVisibility,
} from '../types/document'

interface DocumentManagerProps {
  accessToken: string
  user: AuthenticatedUser
}

const visibilityLabels: Record<DocumentVisibility, string> = {
  department: '仅本部门',
  restricted: '指定部门',
  internal: '全公司',
}

function formatBytes(bytes: number) {
  if (bytes < 1024) return bytes + ' B'
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB'
  return (bytes / 1024 / 1024).toFixed(1) + ' MB'
}

function formatDate(value: string) {
  return new Intl.DateTimeFormat('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  }).format(new Date(value))
}

function fileKind(filename: string) {
  const suffix = filename.split('.').pop()?.toUpperCase()
  return suffix === 'DOCX' ? 'DOC' : suffix ?? 'FILE'
}

const indexStageLabels = {
  saving: '保存文件',
  parsing: '正在解析',
  splitting: '正在切分',
  embedding: '正在向量化',
  vector_storing: '正在写入知识库',
  staging: '正在写入 staging',
  validating: '正在校验新版本',
  activating: '正在切换新版本',
} as const

export function DocumentManager({ accessToken, user }: DocumentManagerProps) {
  const [scope, setScope] = useState<'accessible' | 'managed'>('accessible')
  const [documents, setDocuments] = useState<DocumentListItem[]>([])
  const [indexJobs, setIndexJobs] = useState<
    Record<string, DocumentIndexJobResponse>
  >({})
  const [total, setTotal] = useState(0)
  const [query, setQuery] = useState('')
  const [isLoading, setIsLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [isUploadOpen, setIsUploadOpen] = useState(false)
  const [versionTarget, setVersionTarget] = useState<DocumentListItem | null>(null)
  const [versionHistoryTarget, setVersionHistoryTarget] = useState<DocumentListItem | null>(null)
  const [versions, setVersions] = useState<DocumentVersionItem[]>([])
  const [isLoadingVersions, setIsLoadingVersions] = useState(false)
  const [versionHistoryError, setVersionHistoryError] = useState('')
  const [selectedFile, setSelectedFile] = useState<File | null>(null)
  const [visibility, setVisibility] = useState<DocumentVisibility>('department')
  const [allowedDepartments, setAllowedDepartments] = useState('')
  const [isUploading, setIsUploading] = useState(false)
  const [uploadError, setUploadError] = useState('')
  const [successMessage, setSuccessMessage] = useState('')
  const [pendingDelete, setPendingDelete] = useState<DocumentListItem | null>(null)
  const [isDeleting, setIsDeleting] = useState(false)
  const [retryingDocumentId, setRetryingDocumentId] = useState<string | null>(null)
  const [retryingVersionId, setRetryingVersionId] = useState<string | null>(null)
  const [cancellingDocumentId, setCancellingDocumentId] = useState<string | null>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const canPublishInternal = user.role !== 'department_admin'
  const isDepartmentAdmin = user.role === 'department_admin'

  const filteredDocuments = useMemo(() => {
    const normalized = query.trim().toLowerCase()
    if (!normalized) return documents
    return documents.filter((document) => (
      document.filename.toLowerCase().includes(normalized)
      || document.department_id.toLowerCase().includes(normalized)
    ))
  }, [documents, query])

  const indexedCount = documents.filter((document) => document.status === 'indexed').length
  const totalChunks = documents.reduce((sum, document) => sum + document.chunk_count, 0)
  const departmentCount = new Set(documents.map((document) => document.department_id)).size

  const loadDocuments = useCallback(async () => {
    setIsLoading(true)
    setLoadError('')
    try {
      const response = await getDocuments(accessToken, scope)
      setDocuments(response.items)
      setTotal(response.total)
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : '文档列表加载失败。')
    } finally {
      setIsLoading(false)
    }
  }, [accessToken, scope])

  useEffect(() => {
    void loadDocuments()
  }, [loadDocuments])

  useEffect(() => {
    const processingDocuments = documents.filter((document) => (
      document.status === 'processing' && document.can_manage
    ))
    if (processingDocuments.length === 0) return

    let disposed = false

    async function pollIndexJobs() {
      const results = await Promise.all(
        processingDocuments.map(async (document) => {
          try {
            return await getDocumentIndexStatus(accessToken, document.document_id)
          } catch {
            // 某次轮询失败不应打断其余任务，下一轮会继续尝试。
            return null
          }
        }),
      )
      if (disposed) return

      const latestJobs = results.filter(
        (job): job is DocumentIndexJobResponse => job !== null,
      )
      if (latestJobs.length === 0) return

      setIndexJobs((current) => ({
        ...current,
        ...Object.fromEntries(
          latestJobs.map((job) => [job.document_id, job]),
        ),
      }))

      if (latestJobs.some((job) => (
        job.status === 'succeeded' || job.status === 'failed' || job.status === 'cancelled'
      ))) {
        await loadDocuments()
      }
    }

    void pollIndexJobs()
    const timer = window.setInterval(() => void pollIndexJobs(), 2000)
    return () => {
      disposed = true
      window.clearInterval(timer)
    }
  }, [accessToken, documents, loadDocuments])

  function resetUpload() {
    setSelectedFile(null)
    setVisibility('department')
    setAllowedDepartments('')
    setUploadError('')
    if (fileInputRef.current) fileInputRef.current.value = ''
  }

  function closeUpload() {
    if (isUploading) return
    setIsUploadOpen(false)
    setVersionTarget(null)
    resetUpload()
  }

  function acceptFile(file?: File) {
    if (!file) return
    const suffix = '.' + (file.name.split('.').pop()?.toLowerCase() ?? '')
    if (!['.pdf', '.docx', '.md'].includes(suffix)) {
      setUploadError('只支持 PDF、DOCX 和 Markdown 文件。')
      return
    }
    setUploadError('')
    setSelectedFile(file)
  }

  function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    acceptFile(event.target.files?.[0])
  }

  function handleDrop(event: DragEvent<HTMLButtonElement>) {
    event.preventDefault()
    acceptFile(event.dataTransfer.files?.[0])
  }

  async function handleUpload(event: FormEvent) {
    event.preventDefault()
    if (!selectedFile) {
      setUploadError('请先选择需要入库的文档。')
      return
    }
    if (!versionTarget && visibility === 'restricted' && !allowedDepartments.trim()) {
      setUploadError('指定部门可见时，请填写至少一个协作部门。')
      return
    }

    setIsUploading(true)
    setUploadError('')
    try {
      const response = versionTarget
        ? await uploadDocumentVersion({
          accessToken,
          documentId: versionTarget.document_id,
          file: selectedFile,
        })
        : await uploadDocument({
          accessToken,
          file: selectedFile,
          visibility,
          allowedDepartmentIds: visibility === 'restricted' ? allowedDepartments : '',
        })
      setSuccessMessage(
        response.filename + (versionTarget
          ? ' 的新版本已进入 staging 校验，完成后将自动切换。'
          : ' 的索引任务已创建，正在后台处理。'),
      )
      setIsUploadOpen(false)
      resetUpload()
      await loadDocuments()
      window.setTimeout(() => setSuccessMessage(''), 5000)
    } catch (error) {
      setUploadError(error instanceof Error ? error.message : '文档上传失败。')
    } finally {
      setIsUploading(false)
    }
  }

  async function confirmDelete() {
    if (!pendingDelete) return
    setIsDeleting(true)
    try {
      await deleteDocument(accessToken, pendingDelete.document_id)
      setSuccessMessage(pendingDelete.filename + ' 已从业务库和向量库中删除。')
      setPendingDelete(null)
      await loadDocuments()
      window.setTimeout(() => setSuccessMessage(''), 5000)
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : '删除文档失败。')
    } finally {
      setIsDeleting(false)
    }
  }

  async function retryIndex(document: DocumentListItem) {
    setRetryingDocumentId(document.document_id)
    setLoadError('')
    try {
      await retryDocumentIndex(accessToken, document.document_id)
      setSuccessMessage(document.filename + ' 已重新进入索引队列。')
      await loadDocuments()
      window.setTimeout(() => setSuccessMessage(''), 5000)
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : '重新索引失败。')
    } finally {
      setRetryingDocumentId(null)
    }
  }

  async function retryVersionIndex(version: DocumentVersionItem) {
    if (!versionHistoryTarget) return
    setRetryingVersionId(version.version_id)
    setVersionHistoryError('')
    try {
      await retryDocumentVersionIndex(
        accessToken,
        versionHistoryTarget.document_id,
        version.version_id,
      )
      setSuccessMessage('V' + version.version_number + ' 已重新进入索引队列。')
      const response = await getDocumentVersions(
        accessToken,
        versionHistoryTarget.document_id,
      )
      setVersions(response.items)
      window.setTimeout(() => setSuccessMessage(''), 5000)
    } catch (error) {
      setVersionHistoryError(error instanceof Error ? error.message : '版本重新索引失败。')
    } finally {
      setRetryingVersionId(null)
    }
  }

  async function cancelIndex(document: DocumentListItem) {
    setCancellingDocumentId(document.document_id)
    setLoadError('')
    try {
      await cancelDocumentIndex(accessToken, document.document_id)
      setSuccessMessage(document.filename + ' 的索引任务已取消。')
      await loadDocuments()
      window.setTimeout(() => setSuccessMessage(''), 5000)
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : '取消索引失败。')
    } finally {
      setCancellingDocumentId(null)
    }
  }

  async function openVersionHistory(document: DocumentListItem) {
    setVersionHistoryTarget(document)
    setVersions([])
    setVersionHistoryError('')
    setIsLoadingVersions(true)
    try {
      const response = await getDocumentVersions(accessToken, document.document_id)
      setVersions(response.items)
    } catch (error) {
      setVersionHistoryError(error instanceof Error ? error.message : '版本历史加载失败。')
    } finally {
      setIsLoadingVersions(false)
    }
  }

  return (
    <section className="document-shell">
      <header className="document-header">
        <div>
          <p className="eyebrow">KNOWLEDGE OPERATIONS</p>
          <h1>文档管理</h1>
          <p>{scope === 'accessible' ? '查看当前部门有权访问的企业知识与索引状态。' : '管理归属于当前部门的知识文档。'}</p>
        </div>
        <button className="upload-open-button" type="button" onClick={() => setIsUploadOpen(true)}>
          <span>＋</span> 上传文档
        </button>
      </header>

      {successMessage && <div className="document-toast"><span>✓</span>{successMessage}</div>}

      <div className="document-stats">
        <article><span>01</span><div><strong>{total}</strong><small>文档总数</small></div><i>DOCS</i></article>
        <article><span>02</span><div><strong>{indexedCount}</strong><small>已完成索引</small></div><i>READY</i></article>
        <article><span>03</span><div><strong>{totalChunks}</strong><small>知识片段</small></div><i>CHUNKS</i></article>
        <article><span>04</span><div><strong>{departmentCount}</strong><small>归属部门</small></div><i>ACL</i></article>
      </div>

      <section className="document-table-card">
        <div className="table-toolbar">
          <div><h2>知识资产</h2><span>{filteredDocuments.length} / {total}</span></div>
          {isDepartmentAdmin && (
            <div className="document-scope-switch" role="group" aria-label="文档列表范围">
              <button className={scope === 'accessible' ? 'active' : ''} type="button" onClick={() => setScope('accessible')}>可访问文档</button>
              <button className={scope === 'managed' ? 'active' : ''} type="button" onClick={() => setScope('managed')}>本部门管理</button>
            </div>
          )}
          <label className="document-search"><span>⌕</span><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索文件名或部门" /></label>
          <button type="button" onClick={() => void loadDocuments()} disabled={isLoading}>↻ 刷新</button>
        </div>

        {loadError && <div className="document-error">{loadError}</div>}

        <div className="document-table-wrap">
          <table className="document-table">
            <thead><tr><th>文档</th><th>归属部门</th><th>访问范围</th><th>索引状态</th><th>更新时间</th><th aria-label="操作" /></tr></thead>
            <tbody>
              {isLoading ? (
                <tr><td colSpan={6}><div className="table-empty loading"><span /><p>正在读取知识资产…</p></div></td></tr>
              ) : filteredDocuments.length === 0 ? (
                <tr><td colSpan={6}><div className="table-empty"><span>▤</span><h3>暂无匹配文档</h3><p>上传 PDF、Word 或 Markdown 文件开始构建知识库。</p></div></td></tr>
              ) : filteredDocuments.map((document) => (
                <tr key={document.document_id}>
                  <td><div className="document-name"><span className={'file-icon ' + fileKind(document.filename).toLowerCase()}>{fileKind(document.filename)}</span><div><strong>{document.filename}{!document.can_manage && <i>共享</i>}</strong><small>{formatBytes(document.size)} · {document.chunk_count} Chunks</small></div></div></td>
                  <td><span className="department-tag">{document.department_id}</span></td>
                  <td><div className={'visibility-tag ' + document.visibility}><i />{visibilityLabels[document.visibility] ?? document.visibility}{document.allowed_department_ids.length > 0 && <small> +{document.allowed_department_ids.length}</small>}</div></td>
                  <td>
                    <div className="index-state">
                      <span className={'index-status ' + document.status}><i />{document.status === 'indexed' ? '已索引' : document.status === 'failed' ? '失败' : '处理中'}</span>
                      {document.status === 'processing' && indexJobs[document.document_id] && (
                        <>
                          <div className="index-progress" aria-label={'索引进度 ' + indexJobs[document.document_id].progress + '%'}><i style={{ width: indexJobs[document.document_id].progress + '%' }} /></div>
                          <small>{indexStageLabels[indexJobs[document.document_id].stage ?? 'saving']} · {indexJobs[document.document_id].progress}%</small>
                        </>
                      )}
                      {document.status === 'failed' && document.error_message && <small className="index-error" title={document.error_message}>{document.error_message}</small>}
                    </div>
                  </td>
                  <td><span className="document-date">{formatDate(document.updated_at)}</span></td>
                  <td>{document.can_manage ? <div className="document-actions">
                    {document.status === 'processing' && <button className="cancel-index" type="button" onClick={() => void cancelIndex(document)} disabled={cancellingDocumentId === document.document_id}> {cancellingDocumentId === document.document_id ? '正在取消…' : '取消索引'} </button>}
                    {document.status === 'failed' && <button className="retry-document" type="button" onClick={() => void retryIndex(document)} disabled={retryingDocumentId === document.document_id}> {retryingDocumentId === document.document_id ? '正在重试…' : '重新索引'} </button>}
                    <button className="retry-document" type="button" onClick={() => void openVersionHistory(document)}>版本历史</button>
                    <button className="retry-document" type="button" onClick={() => { setVersionTarget(document); setIsUploadOpen(true) }}>上传新版本</button>
                    <button className="delete-document" type="button" onClick={() => setPendingDelete(document)} aria-label={'删除 ' + document.filename}>删除</button>
                  </div> : <span className="readonly-document" title="该文档由其他部门维护">只读</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {isUploadOpen && (
        <div className="modal-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) closeUpload() }}>
          <section className="upload-modal" role="dialog" aria-modal="true" aria-labelledby="upload-title">
            <header><div><p className="eyebrow">DOCUMENT INGESTION</p><h2 id="upload-title">{versionTarget ? '上传新版本' : '上传知识文档'}</h2></div><button type="button" onClick={closeUpload} aria-label="关闭上传窗口">×</button></header>
            <form onSubmit={handleUpload}>
              <button className={'file-dropzone ' + (selectedFile ? 'selected' : '')} type="button" onClick={() => fileInputRef.current?.click()} onDragOver={(event) => event.preventDefault()} onDrop={handleDrop}>
                <input ref={fileInputRef} type="file" accept=".pdf,.docx,.md" onChange={handleFileChange} tabIndex={-1} />
                <span className="drop-icon">{selectedFile ? '✓' : '⇧'}</span>
                {selectedFile ? <><strong>{selectedFile.name}</strong><span className="selected-file-meta"><b>{formatBytes(selectedFile.size)}</b><em>点击重新选择</em></span></> : <><strong>拖放文档到这里，或点击选择</strong><small>支持 PDF、DOCX、Markdown</small></>}
              </button>

              {versionTarget ? <p className="upload-version-note">将创建 <strong>{versionTarget.filename}</strong> 的新版本；访问范围会继承当前逻辑文档，旧版本会继续对外提供检索，直到新版本完成校验。</p> : <fieldset className="visibility-fieldset">
                <legend>访问范围</legend>
                <div className="visibility-options">
                  <label><input type="radio" name="visibility" checked={visibility === 'department'} onChange={() => setVisibility('department')} /><span><strong>仅本部门</strong><small>只有 {user.department_id} 部门可访问</small></span></label>
                  <label><input type="radio" name="visibility" checked={visibility === 'restricted'} onChange={() => setVisibility('restricted')} /><span><strong>指定部门</strong><small>本部门与协作部门共同访问</small></span></label>
                  {canPublishInternal && <label><input type="radio" name="visibility" checked={visibility === 'internal'} onChange={() => setVisibility('internal')} /><span><strong>全公司</strong><small>当前租户内所有部门可访问</small></span></label>}
                </div>
              </fieldset>}

              {!versionTarget && visibility === 'restricted' && <label className="department-input"><span>协作部门 ID</span><input value={allowedDepartments} onChange={(event) => setAllowedDepartments(event.target.value)} placeholder="例如 Sales,HR（使用英文逗号分隔）" /><small>文档始终归属 {user.department_id}，这里只增加可访问部门。</small></label>}
              {uploadError && <div className="upload-error">{uploadError}</div>}
              <footer><button type="button" onClick={closeUpload} disabled={isUploading}>取消</button><button className="upload-submit" type="submit" disabled={isUploading}>{isUploading ? '正在解析并建立索引…' : versionTarget ? '上传新版本并校验' : '上传并建立索引'}<span>→</span></button></footer>
            </form>
          </section>
        </div>
      )}

      {pendingDelete && (
        <div className="modal-backdrop" role="presentation">
          <section className="confirm-modal" role="alertdialog" aria-modal="true" aria-labelledby="delete-title">
            <span className="confirm-icon">!</span><h2 id="delete-title">删除这份知识文档？</h2><p><strong>{pendingDelete.filename}</strong> 的业务记录、原文件和全部向量片段都会被删除，之后将无法被知识库检索。</p>
            <div><button type="button" onClick={() => setPendingDelete(null)} disabled={isDeleting}>取消</button><button type="button" onClick={() => void confirmDelete()} disabled={isDeleting}>{isDeleting ? '正在删除…' : '确认删除'}</button></div>
          </section>
        </div>
      )}

      {versionHistoryTarget && (
        <div className="modal-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setVersionHistoryTarget(null) }}>
          <section className="confirm-modal version-history-modal" role="dialog" aria-modal="true" aria-labelledby="version-history-title">
            <h2 id="version-history-title">版本历史</h2>
            <p><strong>{versionHistoryTarget.filename}</strong> 的每次上传均会保留原文件、解析结果和引用快照。</p>
            {isLoadingVersions ? <p>正在读取版本记录…</p> : versionHistoryError ? <p className="index-error">{versionHistoryError}</p> : <ul className="version-history-list">
              {versions.map((version) => <li key={version.version_id}><div><strong>V{version.version_number}</strong><span className={'index-status ' + (version.status === 'active' ? 'indexed' : version.status === 'failed' ? 'failed' : 'processing')}><i />{version.status === 'active' ? '当前版本' : version.status === 'staged' ? '已完成 staging' : version.status === 'archived' ? '已归档' : version.status === 'failed' ? '失败' : '处理中'}</span></div><small>{formatBytes(version.size)} · {version.chunk_count} Chunks · {formatDate(version.created_at)}</small>{version.total_page_count > 0 && <small>页面：共 {version.total_page_count} 页 · 复用 {version.reused_page_count} 页 · 重建 {version.rebuild_page_count} 页</small>}{version.error_message && <small className="index-error">{version.error_message}</small>}{version.status === 'failed' && <button className="retry-document" type="button" onClick={() => void retryVersionIndex(version)} disabled={retryingVersionId === version.version_id}>{retryingVersionId === version.version_id ? '正在重试…' : '重新索引此版本'}</button>}</li>)}
            </ul>}
            <div><button type="button" onClick={() => setVersionHistoryTarget(null)}>关闭</button></div>
          </section>
        </div>
      )}
    </section>
  )
}
