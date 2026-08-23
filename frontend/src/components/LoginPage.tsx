import { useState, type FormEvent } from 'react'

import { ApiError, login } from '../lib/api'
import type { AuthSession } from '../types/auth'

interface LoginPageProps {
  onAuthenticated: (session: AuthSession) => void
}

export function LoginPage({ onAuthenticated }: LoginPageProps) {
  const [tenantId, setTenantId] = useState('company_a')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [isSubmitting, setIsSubmitting] = useState(false)

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError('')
    setIsSubmitting(true)

    try {
      const response = await login({
        tenant_id: tenantId.trim(),
        username: username.trim(),
        password,
      })

      onAuthenticated({
        accessToken: response.access_token,
        expiresIn: response.expires_in,
        user: response.user,
      })
    } catch (requestError) {
      if (requestError instanceof ApiError) {
        setError(requestError.message)
      } else {
        setError('无法连接服务，请确认后端已经启动。')
      }
    } finally {
      setIsSubmitting(false)
    }
  }

  return (
    <main className="login-page">
      <section className="login-intro" aria-labelledby="product-title">
        <div className="brand-mark" aria-hidden="true">
          <span />
          <span />
          <span />
        </div>
        <p className="eyebrow">ENTERPRISE AGENTIC RAG</p>
        <h1 id="product-title">
          让企业知识
          <br />
          <span>找得到，也信得过。</span>
        </h1>
        <p className="intro-copy">
          基于权限感知检索、Agent 工具编排与可追溯引用，连接企业制度、项目资料和实时公开信息。
        </p>

        <div className="feature-list" aria-label="系统能力">
          <article>
            <strong>01</strong>
            <div>
              <h2>权限前置</h2>
              <p>租户与部门权限在检索阶段生效</p>
            </div>
          </article>
          <article>
            <strong>02</strong>
            <div>
              <h2>多工具协作</h2>
              <p>知识库、联网搜索与计算器智能路由</p>
            </div>
          </article>
          <article>
            <strong>03</strong>
            <div>
              <h2>来源可追溯</h2>
              <p>文档页码与网页来源结构化呈现</p>
            </div>
          </article>
        </div>
      </section>

      <section className="login-panel" aria-labelledby="login-title">
        <div className="login-card">
          <div className="card-heading">
            <p className="status-line"><span /> 服务已就绪</p>
            <h2 id="login-title">登录知识工作台</h2>
            <p>使用你的企业租户账号继续</p>
          </div>

          <form onSubmit={handleSubmit}>
            <label htmlFor="tenant-id">租户 ID</label>
            <input
              id="tenant-id"
              name="tenant-id"
              value={tenantId}
              onChange={(event) => setTenantId(event.target.value)}
              autoComplete="organization"
              required
            />

            <label htmlFor="username">用户名</label>
            <input
              id="username"
              name="username"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              autoComplete="username"
              placeholder="请输入用户名"
              required
            />

            <label htmlFor="password">密码</label>
            <input
              id="password"
              name="password"
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete="current-password"
              placeholder="至少 8 位字符"
              minLength={8}
              required
            />

            {error && <p className="form-error" role="alert">{error}</p>}

            <button className="primary-button" type="submit" disabled={isSubmitting}>
              {isSubmitting ? '正在验证身份…' : '进入工作台'}
              {!isSubmitting && <span aria-hidden="true">→</span>}
            </button>
          </form>

          <p className="security-note">
            <span aria-hidden="true">◆</span>
            登录身份将用于知识检索权限过滤
          </p>
        </div>
      </section>
    </main>
  )
}
