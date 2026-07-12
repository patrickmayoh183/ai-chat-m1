// 统一的 API 封装：token 管理 + 自动附带 Authorization。
import { ref } from 'vue'

const TOKEN_KEY = 'rag_token'
const USER_KEY = 'rag_user'

// 响应式登录态，组件可直接用
export const token = ref<string | null>(localStorage.getItem(TOKEN_KEY))
export const username = ref<string | null>(localStorage.getItem(USER_KEY))

export function setAuth(t: string, u: string) {
  token.value = t
  username.value = u
  localStorage.setItem(TOKEN_KEY, t)
  localStorage.setItem(USER_KEY, u)
}

export function clearAuth() {
  token.value = null
  username.value = null
  localStorage.removeItem(TOKEN_KEY)
  localStorage.removeItem(USER_KEY)
}

function authHeaders(extra: Record<string, string> = {}): Record<string, string> {
  return token.value ? { ...extra, Authorization: `Bearer ${token.value}` } : extra
}

/** 普通 JSON 请求；401 时自动登出。 */
export async function apiFetch(path: string, options: RequestInit = {}): Promise<Response> {
  const resp = await fetch(path, { ...options, headers: authHeaders(options.headers as Record<string, string>) })
  if (resp.status === 401) clearAuth()
  return resp
}

/** 供 SSE 流式使用，返回原始 Response（带 Authorization）。 */
export function streamFetch(path: string, body: unknown): Promise<Response> {
  return fetch(path, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(body),
  })
}

export interface Me {
  username: string
  dailyLimit: number
  usedToday: number
  remaining: number
}

export async function login(u: string, p: string): Promise<void> {
  const resp = await fetch('/api/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username: u, password: p }),
  })
  if (!resp.ok) throw new Error((await resp.json().catch(() => ({}))).message || '登录失败')
  const data = await resp.json()
  setAuth(data.token, data.username)
}

export async function register(u: string, p: string): Promise<void> {
  const resp = await fetch('/api/auth/register', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username: u, password: p }),
  })
  if (!resp.ok) throw new Error((await resp.json().catch(() => ({}))).message || '注册失败')
  const data = await resp.json()
  setAuth(data.token, data.username)
}

export async function fetchMe(): Promise<Me | null> {
  const resp = await apiFetch('/api/user/me')
  if (!resp.ok) return null
  return resp.json()
}
