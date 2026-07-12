<script setup lang="ts">
import { ref, nextTick, onMounted } from 'vue'
import DocumentPanel from './components/DocumentPanel.vue'
import LoginView from './components/LoginView.vue'
import { renderMarkdown } from './markdown'
import {
  token,
  username,
  clearAuth,
  streamFetch,
  fetchMe,
  listConversations,
  createConversation,
  getConversation,
  appendMessage,
  deleteConversation,
  type Me,
  type ConvSummary,
} from './api'
import 'highlight.js/styles/github.css'

interface Source {
  filename: string
  score: number
}
interface Message {
  role: 'user' | 'assistant'
  content: string
  sources?: Source[]
  rewritten?: string
}

const messages = ref<Message[]>([])
const input = ref('')
const loading = ref(false)
const listRef = ref<HTMLDivElement | null>(null)
const me = ref<Me | null>(null)
const panelOpen = ref(false)   // 移动端文档抽屉开关
const conversations = ref<ConvSummary[]>([])
const currentConvId = ref<number | null>(null)

async function refreshMe() {
  me.value = await fetchMe()
}

async function loadConversations() {
  conversations.value = await listConversations()
}

async function onAuthed() {
  await refreshMe()
  await loadConversations()
}

function logout() {
  clearAuth()
  messages.value = []
  me.value = null
  conversations.value = []
  currentConvId.value = null
}

/** 打开一段历史对话，载入其消息后可继续追问。 */
async function openConversation(id: number) {
  if (loading.value) return
  const c = await getConversation(id)
  if (!c) return
  messages.value = c.messages.map((m) => ({
    role: m.role,
    content: m.content,
    sources: m.sources ? JSON.parse(m.sources) : undefined,
    rewritten: m.rewritten || undefined,
  }))
  currentConvId.value = id
  panelOpen.value = false
  await scrollToBottom()
}

async function removeConversation(id: number) {
  await deleteConversation(id)
  if (currentConvId.value === id) newConversation()
  await loadConversations()
}

onMounted(() => {
  if (token.value) {
    refreshMe()
    loadConversations()
  }
})

async function scrollToBottom() {
  await nextTick()
  listRef.value?.scrollTo({ top: listRef.value.scrollHeight })
}

function newConversation() {
  if (loading.value) return
  messages.value = []
  currentConvId.value = null
}

async function send() {
  const text = input.value.trim()
  if (!text || loading.value) return

  // 组装要发给后端的历史（本轮之前的完整对话）
  const history = messages.value.map((m) => ({ role: m.role, content: m.content }))

  messages.value.push({ role: 'user', content: text })
  input.value = ''
  loading.value = true

  const assistant = ref<Message>({ role: 'assistant', content: '', sources: [] })
  messages.value.push(assistant.value)
  await scrollToBottom()

  // 会话持久化：首条消息时懒创建会话，并保存用户消息（尽力而为，失败不阻塞聊天）
  try {
    if (currentConvId.value == null) {
      const id = await createConversation(text.slice(0, 40))
      if (id != null) {
        currentConvId.value = id
        await loadConversations()
      }
    }
    if (currentConvId.value != null) {
      await appendMessage(currentConvId.value, { role: 'user', content: text })
    }
  } catch {
    // 持久化失败不影响对话
  }

  try {
    const resp = await streamFetch('/api/chat/stream', { message: text, history })

    if (resp.status === 429) {
      assistant.value.content = '⚠️ 今日提问配额已用完，请明天再来。'
      return
    }
    if (resp.status === 401) {
      assistant.value.content = '登录已过期，请重新登录。'
      logout()
      return
    }
    if (!resp.ok || !resp.body) {
      assistant.value.content = `请求失败：${resp.status}`
      return
    }

    const reader = resp.body.getReader()
    const decoder = new TextDecoder('utf-8')
    let buffer = ''

    let streamDone = false
    while (!streamDone) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })

      const parts = buffer.split('\n\n')
      buffer = parts.pop() ?? ''

      for (const part of parts) {
        const line = part.trim()
        if (!line.startsWith('data:')) continue
        const data = line.slice(5).trim()
        if (data === '[DONE]') { streamDone = true; break }  // 收到结束标记，主动退出
        try {
          const parsed = JSON.parse(data)
          if (parsed.sources) {
            assistant.value.sources = parsed.sources
            if (parsed.rewritten_query) assistant.value.rewritten = parsed.rewritten_query
          } else if (parsed.delta) {
            assistant.value.content += parsed.delta
            await scrollToBottom()
          } else if (parsed.error) {
            assistant.value.content += `\n[错误] ${parsed.error}`
          }
        } catch {
          // 忽略解析不了的内容
        }
      }
    }
  } catch (e) {
    // 流关闭瞬间偶发抛错：若答案已生成，别用错误覆盖它
    if (!assistant.value.content) {
      assistant.value.content = `网络错误：${(e as Error).message}`
    }
  } finally {
    loading.value = false
    await scrollToBottom()
    refreshMe() // 刷新剩余配额

    // 保存助手回复并刷新会话列表（更新排序/标题）
    if (currentConvId.value != null && assistant.value.content) {
      try {
        await appendMessage(currentConvId.value, {
          role: 'assistant',
          content: assistant.value.content,
          sources:
            assistant.value.sources && assistant.value.sources.length
              ? JSON.stringify(assistant.value.sources)
              : null,
          rewritten: assistant.value.rewritten ?? null,
        })
        await loadConversations()
      } catch {
        // 持久化失败不影响展示
      }
    }
  }
}

function uniqueSources(sources?: Source[]): string[] {
  if (!sources) return []
  return [...new Set(sources.map((s) => s.filename))]
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault()
    send()
  }
}
</script>

<template>
  <!-- 未登录：显示登录/注册 -->
  <LoginView v-if="!token" @authed="onAuthed" />

  <!-- 已登录：主界面 -->
  <div v-else class="app">
    <!-- 移动端遮罩：点击关闭抽屉 -->
    <div v-if="panelOpen" class="panel-overlay" @click="panelOpen = false"></div>
    <div class="panel-wrap" :class="{ open: panelOpen }">
      <div class="side">
        <!-- 对话历史 -->
        <section class="conv-section">
          <div class="side-title">💬 对话历史</div>
          <ul class="conv-list">
            <li
              v-for="c in conversations"
              :key="c.id"
              class="conv-item"
              :class="{ active: c.id === currentConvId }"
              @click="openConversation(c.id)"
            >
              <span class="conv-title" :title="c.title">{{ c.title }}</span>
              <button class="conv-del" title="删除" @click.stop="removeConversation(c.id)">✕</button>
            </li>
            <li v-if="conversations.length === 0" class="conv-empty">还没有历史对话</li>
          </ul>
        </section>
        <!-- 知识库 -->
        <DocumentPanel />
      </div>
    </div>

    <div class="chat">
      <header class="header">
        <button class="panel-toggle" title="知识库" @click="panelOpen = !panelOpen">📁</button>
        <span class="title">🤖 AI 知识库助手 · M4</span>
        <div class="header-right">
          <span v-if="me" class="quota" :class="{ low: me.remaining <= 3 }">
            剩余 {{ me.remaining }}/{{ me.dailyLimit }}
          </span>
          <span class="user">{{ username }}</span>
          <button class="new-btn" :disabled="loading" @click="newConversation">＋ 新对话</button>
          <button class="new-btn" @click="logout">退出</button>
        </div>
      </header>

      <div ref="listRef" class="list">
        <div v-if="messages.length === 0" class="empty">
          先在左侧上传文档，再问它文档里的内容（支持多轮追问）
        </div>
        <div v-for="(m, i) in messages" :key="i" class="row" :class="m.role">
          <div class="bubble">
            <!-- 用户消息纯文本；助手消息渲染 Markdown -->
            <template v-if="m.role === 'user'">{{ m.content }}</template>
            <div v-else class="md" v-html="renderMarkdown(m.content)"></div>
            <span v-if="loading && i === messages.length - 1" class="cursor">▋</span>

            <div v-if="m.rewritten" class="rewritten">🔎 检索问题已改写为：{{ m.rewritten }}</div>
            <div
              v-if="m.role === 'assistant' && uniqueSources(m.sources).length"
              class="sources"
            >
              来源：
              <span v-for="s in uniqueSources(m.sources)" :key="s" class="src-tag">{{ s }}</span>
            </div>
          </div>
        </div>
      </div>

      <div class="input-bar">
        <textarea
          v-model="input"
          :disabled="loading"
          placeholder="输入问题，Enter 发送 / Shift+Enter 换行"
          @keydown="onKeydown"
        />
        <button :disabled="loading || !input.trim()" @click="send">
          {{ loading ? '生成中…' : '发送' }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.app {
  display: flex;
  height: 100vh;
  max-width: 1000px;
  margin: 0 auto;
  background: #fff;
}
.chat {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.header {
  padding: 14px 20px;
  font-weight: 600;
  border-bottom: 1px solid #eee;
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.header-right {
  display: flex;
  align-items: center;
  gap: 10px;
}
.quota {
  font-size: 12px;
  color: #2f9e44;
  background: #ebfbee;
  padding: 3px 10px;
  border-radius: 10px;
}
.quota.low {
  color: #e8590c;
  background: #fff4e6;
}
.user {
  font-size: 13px;
  color: #495057;
}
.new-btn {
  font-size: 13px;
  font-weight: 400;
  padding: 5px 12px;
  border: 1px solid #dcdfe6;
  border-radius: 6px;
  background: #fff;
  cursor: pointer;
}
.new-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

/* 左侧栏：对话历史(上) + 知识库(下) */
.side {
  display: flex;
  flex-direction: column;
  width: 240px;
  height: 100%;
  background: #fafbfc;
  border-right: 1px solid #eee;
}
.conv-section {
  flex: 1 1 55%;
  min-height: 120px;
  display: flex;
  flex-direction: column;
  padding: 16px 12px 8px;
  border-bottom: 1px solid #e9ecef;
  overflow: hidden;
}
.side-title {
  font-weight: 600;
  font-size: 14px;
  margin-bottom: 10px;
  padding: 0 4px;
}
.conv-list {
  flex: 1;
  overflow-y: auto;
  list-style: none;
  margin: 0;
  padding: 0;
}
.conv-item {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 10px;
  border-radius: 6px;
  cursor: pointer;
  font-size: 13px;
  color: #343a40;
}
.conv-item:hover {
  background: #eef1f4;
}
.conv-item.active {
  background: #e7f0ff;
  color: #1c4fd8;
}
.conv-title {
  flex: 1;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.conv-del {
  flex-shrink: 0;
  border: none;
  background: transparent;
  color: #adb5bd;
  cursor: pointer;
  font-size: 12px;
  visibility: hidden;
}
.conv-item:hover .conv-del,
.conv-item.active .conv-del {
  visibility: visible;
}
.conv-del:hover {
  color: #e03131;
}
.conv-empty {
  font-size: 13px;
  color: #9aa0a6;
  text-align: center;
  margin-top: 16px;
}
.list {
  flex: 1;
  overflow-y: auto;
  padding: 20px;
}
.empty {
  color: #9aa0a6;
  text-align: center;
  margin-top: 40px;
}
.row {
  display: flex;
  margin-bottom: 14px;
}
.row.user {
  justify-content: flex-end;
}
.bubble {
  max-width: 80%;
  padding: 10px 14px;
  border-radius: 12px;
  line-height: 1.6;
  word-break: break-word;
}
.row.user .bubble {
  background: #4c6ef5;
  color: #fff;
  white-space: pre-wrap;
}
.row.assistant .bubble {
  background: #f1f3f5;
  color: #1f2329;
}
.cursor {
  animation: blink 1s steps(1) infinite;
}
@keyframes blink {
  50% { opacity: 0; }
}
.rewritten {
  margin-top: 8px;
  font-size: 12px;
  color: #f08c00;
}
.sources {
  margin-top: 8px;
  font-size: 12px;
  color: #868e96;
}
.src-tag {
  display: inline-block;
  background: #e7f0ff;
  color: #4c6ef5;
  padding: 1px 8px;
  border-radius: 10px;
  margin-right: 6px;
}
.input-bar {
  display: flex;
  gap: 10px;
  padding: 14px 20px;
  border-top: 1px solid #eee;
}
textarea {
  flex: 1;
  resize: none;
  height: 48px;
  padding: 12px;
  border: 1px solid #dcdfe6;
  border-radius: 8px;
  font-family: inherit;
  font-size: 14px;
  outline: none;
}
textarea:focus {
  border-color: #4c6ef5;
}
.input-bar button {
  padding: 0 22px;
  border: none;
  border-radius: 8px;
  background: #4c6ef5;
  color: #fff;
  font-size: 14px;
  cursor: pointer;
}
.input-bar button:disabled {
  background: #b5c0f0;
  cursor: not-allowed;
}

/* 桌面端：文档栏正常内联，抽屉按钮/遮罩隐藏 */
.panel-wrap {
  display: flex;
}
.panel-toggle,
.panel-overlay {
  display: none;
}

/* ===== 移动端（≤640px）===== */
@media (max-width: 640px) {
  .app {
    max-width: none;
  }

  /* 文档栏改为从左滑出的抽屉 */
  .panel-wrap {
    position: fixed;
    top: 0;
    left: 0;
    height: 100vh;
    z-index: 30;
    transform: translateX(-100%);
    transition: transform 0.25s ease;
    box-shadow: 2px 0 12px rgba(0, 0, 0, 0.15);
  }
  .panel-wrap.open {
    transform: translateX(0);
  }
  .panel-overlay {
    display: block;
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.35);
    z-index: 20;
  }
  .panel-toggle {
    display: inline-flex;
    align-items: center;
    background: none;
    border: none;
    font-size: 18px;
    cursor: pointer;
    padding: 0 4px 0 0;
  }

  /* 顶栏更紧凑、允许换行 */
  .header {
    padding: 10px 12px;
    flex-wrap: wrap;
    gap: 6px;
  }
  .title {
    font-size: 14px;
  }
  .header-right {
    gap: 6px;
    flex-wrap: wrap;
  }
  .user {
    display: none;   /* 窄屏隐藏用户名，省出空间 */
  }

  .list {
    padding: 12px;
  }
  .bubble {
    max-width: 88%;
  }
  .input-bar {
    padding: 10px 12px;
    gap: 8px;
  }
  .input-bar button {
    padding: 0 16px;
  }
}
</style>

<!-- Markdown 渲染内容的样式（非 scoped，作用于 v-html 生成的元素） -->
<style>
.md p {
  margin: 0 0 8px;
}
.md p:last-child {
  margin-bottom: 0;
}
.md pre {
  background: #f6f8fa;
  padding: 12px;
  border-radius: 8px;
  overflow-x: auto;
  margin: 8px 0;
}
.md code {
  font-family: 'SFMono-Regular', Consolas, monospace;
  font-size: 13px;
}
.md :not(pre) > code {
  background: rgba(0, 0, 0, 0.06);
  padding: 1px 5px;
  border-radius: 4px;
}
.md ul,
.md ol {
  padding-left: 22px;
  margin: 6px 0;
}
.md table {
  border-collapse: collapse;
  margin: 8px 0;
}
.md th,
.md td {
  border: 1px solid #dee2e6;
  padding: 5px 10px;
}
.md blockquote {
  border-left: 3px solid #ced4da;
  margin: 8px 0;
  padding-left: 12px;
  color: #666;
}
</style>
