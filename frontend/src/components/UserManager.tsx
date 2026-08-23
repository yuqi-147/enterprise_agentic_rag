import {
  type FormEvent,
  useCallback,
  useEffect,
  useMemo,
  useState,
} from 'react'

import { createUser, getUsers, updateUserStatus } from '../lib/api'
import type { AuthenticatedUser } from '../types/auth'
import type { AssignableRole, ManagedUser } from '../types/user'

interface UserManagerProps {
  accessToken: string
  currentUser: AuthenticatedUser
}

const roleLabels: Record<string, string> = {
  tenant_admin: '租户管理员',
  knowledge_admin: '知识库管理员',
  department_admin: '部门管理员',
  uploader: '文档上传者',
  employee: '普通员工',
}

const roleDescriptions: Record<AssignableRole, string> = {
  employee: '使用知识问答，不能管理文档和用户',
  uploader: '预留的文档上传角色，当前管理接口仍受后端权限约束',
  department_admin: '管理本部门文档并维护部门知识',
  knowledge_admin: '管理租户内全部知识文档',
}

function formatDate(value: string) {
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(new Date(value))
}

export function UserManager({ accessToken, currentUser }: UserManagerProps) {
  const [users, setUsers] = useState<ManagedUser[]>([])
  const [total, setTotal] = useState(0)
  const [query, setQuery] = useState('')
  const [roleFilter, setRoleFilter] = useState('all')
  const [isLoading, setIsLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [successMessage, setSuccessMessage] = useState('')
  const [isCreateOpen, setIsCreateOpen] = useState(false)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [departmentId, setDepartmentId] = useState('')
  const [role, setRole] = useState<AssignableRole>('employee')
  const [isCreating, setIsCreating] = useState(false)
  const [createError, setCreateError] = useState('')
  const [pendingStatusUser, setPendingStatusUser] = useState<ManagedUser | null>(null)
  const [isUpdatingStatus, setIsUpdatingStatus] = useState(false)

  const loadUsers = useCallback(async () => {
    setIsLoading(true)
    setLoadError('')
    try {
      const response = await getUsers(accessToken)
      setUsers(response.items)
      setTotal(response.total)
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : '用户列表加载失败。')
    } finally {
      setIsLoading(false)
    }
  }, [accessToken])

  useEffect(() => {
    void loadUsers()
  }, [loadUsers])

  const departments = useMemo(
    () => [...new Set(users.map((user) => user.department_id))].sort(),
    [users],
  )

  const filteredUsers = useMemo(() => {
    const normalized = query.trim().toLowerCase()
    return users.filter((user) => {
      const matchesQuery = !normalized
        || user.username.toLowerCase().includes(normalized)
        || user.department_id.toLowerCase().includes(normalized)
      return matchesQuery && (roleFilter === 'all' || user.role === roleFilter)
    })
  }, [query, roleFilter, users])

  const activeCount = users.filter((user) => user.is_active).length
  const adminCount = users.filter((user) => user.role.includes('admin')).length

  function resetCreateForm() {
    setUsername('')
    setPassword('')
    setDepartmentId('')
    setRole('employee')
    setCreateError('')
  }

  function closeCreate() {
    if (isCreating) return
    setIsCreateOpen(false)
    resetCreateForm()
  }

  async function handleCreate(event: FormEvent) {
    event.preventDefault()
    if (!username.trim() || !departmentId.trim()) {
      setCreateError('用户名和部门 ID 不能为空。')
      return
    }
    if (password.length < 8) {
      setCreateError('密码至少需要 8 个字符。')
      return
    }

    setIsCreating(true)
    setCreateError('')
    try {
      const created = await createUser(accessToken, {
        username: username.trim(),
        password,
        department_id: departmentId.trim(),
        role,
      })
      setSuccessMessage(created.username + ' 已创建并加入 ' + created.department_id + ' 部门。')
      setIsCreateOpen(false)
      resetCreateForm()
      await loadUsers()
      window.setTimeout(() => setSuccessMessage(''), 5000)
    } catch (error) {
      setCreateError(error instanceof Error ? error.message : '创建用户失败。')
    } finally {
      setIsCreating(false)
    }
  }

  async function confirmStatusUpdate() {
    if (!pendingStatusUser) return
    const nextStatus = !pendingStatusUser.is_active
    setIsUpdatingStatus(true)
    try {
      const updated = await updateUserStatus(accessToken, pendingStatusUser.user_id, nextStatus)
      setSuccessMessage(updated.username + (updated.is_active ? ' 已重新启用。' : ' 已停用，现有登录凭据将无法继续使用。'))
      setPendingStatusUser(null)
      await loadUsers()
      window.setTimeout(() => setSuccessMessage(''), 5000)
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : '用户状态更新失败。')
    } finally {
      setIsUpdatingStatus(false)
    }
  }

  return (
    <section className="user-shell">
      <header className="user-header">
        <div><p className="eyebrow">IDENTITY & ACCESS</p><h1>用户与权限</h1><p>在租户边界内管理账号、部门归属和角色权限。</p></div>
        <button className="create-user-button" type="button" onClick={() => setIsCreateOpen(true)}><span>＋</span> 创建用户</button>
      </header>

      {successMessage && <div className="document-toast"><span>✓</span>{successMessage}</div>}

      <section className="access-overview">
        <div className="access-hero">
          <div><p className="eyebrow">TENANT SECURITY BOUNDARY</p><h2>{currentUser.tenant_id}</h2><p>用户身份决定可访问的部门知识；所有权限都由后端 JWT 身份强制执行。</p></div>
          <div className="access-metric"><span>ACTIVE USERS</span><strong>{activeCount}<small> / {total}</small></strong><i><b style={{ width: total ? (activeCount / total * 100) + '%' : '0%' }} /></i></div>
        </div>
        <div className="access-mini-stats">
          <article><span>部门</span><strong>{departments.length}</strong><small>已建立组织单元</small></article>
          <article><span>管理员</span><strong>{adminCount}</strong><small>拥有管理权限</small></article>
        </div>
      </section>

      <section className="user-table-card">
        <div className="user-toolbar">
          <div><h2>租户成员</h2><span>{filteredUsers.length} / {total}</span></div>
          <label className="user-search"><span>⌕</span><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索用户名或部门" /></label>
          <select value={roleFilter} onChange={(event) => setRoleFilter(event.target.value)} aria-label="按角色筛选"><option value="all">全部角色</option>{Object.entries(roleLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select>
          <button type="button" onClick={() => void loadUsers()} disabled={isLoading}>↻</button>
        </div>

        {loadError && <div className="document-error">{loadError}</div>}

        <div className="user-table-wrap">
          <table className="user-table">
            <thead><tr><th>成员</th><th>部门</th><th>角色</th><th>账号状态</th><th>加入时间</th><th aria-label="操作" /></tr></thead>
            <tbody>
              {isLoading ? <tr><td colSpan={6}><div className="table-empty loading"><span /><p>正在读取租户成员…</p></div></td></tr> : filteredUsers.length === 0 ? <tr><td colSpan={6}><div className="table-empty"><span>◎</span><h3>暂无匹配用户</h3><p>调整筛选条件，或创建新的租户成员。</p></div></td></tr> : filteredUsers.map((user) => (
                <tr key={user.user_id}>
                  <td><div className="member-name"><span>{user.username.slice(0, 1).toUpperCase()}</span><div><strong>{user.username}{user.user_id === currentUser.user_id && <i>当前账号</i>}</strong><small>{user.user_id.slice(0, 8)}</small></div></div></td>
                  <td><span className="department-tag">{user.department_id}</span></td>
                  <td><span className={'role-tag ' + user.role}>{roleLabels[user.role] ?? user.role}</span></td>
                  <td><span className={'account-status ' + (user.is_active ? 'active' : 'inactive')}><i />{user.is_active ? '正常' : '已停用'}</span></td>
                  <td><span className="document-date">{formatDate(user.created_at)}</span></td>
                  <td><button className={'status-action ' + (user.is_active ? 'disable' : 'enable')} type="button" onClick={() => setPendingStatusUser(user)} disabled={user.user_id === currentUser.user_id} title={user.user_id === currentUser.user_id ? '不能停用当前登录账号' : undefined}>{user.is_active ? '停用' : '启用'}</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {isCreateOpen && (
        <div className="modal-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) closeCreate() }}>
          <section className="create-user-modal" role="dialog" aria-modal="true" aria-labelledby="create-user-title">
            <header><div><p className="eyebrow">NEW TENANT MEMBER</p><h2 id="create-user-title">创建租户用户</h2></div><button type="button" onClick={closeCreate} aria-label="关闭创建用户窗口">×</button></header>
            <form onSubmit={handleCreate}>
              <div className="form-grid">
                <label><span>用户名</span><input value={username} onChange={(event) => setUsername(event.target.value)} maxLength={100} placeholder="例如 sales_user" autoFocus /></label>
                <label><span>部门 ID</span><input value={departmentId} onChange={(event) => setDepartmentId(event.target.value)} maxLength={100} placeholder="例如 Sales" list="department-options" /><datalist id="department-options">{departments.map((department) => <option key={department} value={department} />)}</datalist></label>
              </div>
              <label className="password-field"><span>初始密码</span><input type="password" value={password} onChange={(event) => setPassword(event.target.value)} minLength={8} maxLength={128} placeholder="至少 8 个字符" autoComplete="new-password" /><small>请通过安全渠道将初始密码交给用户。</small></label>
              <fieldset className="role-fieldset"><legend>分配角色</legend><div>{(Object.keys(roleDescriptions) as AssignableRole[]).map((roleValue) => <label key={roleValue}><input type="radio" name="role" checked={role === roleValue} onChange={() => setRole(roleValue)} /><span><strong>{roleLabels[roleValue]}</strong><small>{roleDescriptions[roleValue]}</small></span></label>)}</div></fieldset>
              {createError && <div className="upload-error">{createError}</div>}
              <footer><button type="button" onClick={closeCreate} disabled={isCreating}>取消</button><button className="create-submit" type="submit" disabled={isCreating}>{isCreating ? '正在创建…' : '创建用户'}<span>→</span></button></footer>
            </form>
          </section>
        </div>
      )}

      {pendingStatusUser && (
        <div className="modal-backdrop" role="presentation">
          <section className="confirm-modal" role="alertdialog" aria-modal="true" aria-labelledby="status-title">
            <span className={'confirm-icon ' + (pendingStatusUser.is_active ? '' : 'enable')}>{pendingStatusUser.is_active ? '!' : '✓'}</span>
            <h2 id="status-title">{pendingStatusUser.is_active ? '停用这个账号？' : '重新启用这个账号？'}</h2>
            <p>{pendingStatusUser.is_active ? <><strong>{pendingStatusUser.username}</strong> 将无法继续登录和访问知识库，但用户记录会保留。</> : <><strong>{pendingStatusUser.username}</strong> 将恢复登录及其角色对应的访问权限。</>}</p>
            <div><button type="button" onClick={() => setPendingStatusUser(null)} disabled={isUpdatingStatus}>取消</button><button className={pendingStatusUser.is_active ? '' : 'enable'} type="button" onClick={() => void confirmStatusUpdate()} disabled={isUpdatingStatus}>{isUpdatingStatus ? '正在更新…' : pendingStatusUser.is_active ? '确认停用' : '确认启用'}</button></div>
          </section>
        </div>
      )}
    </section>
  )
}
