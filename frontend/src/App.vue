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
const docOpen = ref(false)     // 移动端·知识库抽屉
const histOpen = ref(false)    // 移动端·对话历史抽屉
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
  docOpen.value = false
  histOpen.value = false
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
    <div class="shell">
      <!-- 移动端抽屉遮罩 -->
      <div
        v-if="docOpen || histOpen"
        class="rail-overlay"
        @click="docOpen = false; histOpen = false"
      ></div>

      <!-- 左栏：知识库 -->
      <aside class="rail rail-left" :class="{ open: docOpen }">
        <DocumentPanel />
      </aside>

      <!-- 中栏：聊天 -->
      <div class="chat">
        <header class="header">
          <button class="rail-toggle" title="知识库" @click="docOpen = !docOpen">📁</button>
          <span class="brand"><span class="brand-dot">🤖</span> AI 知识库助手</span>
          <div class="header-right">
            <span v-if="me" class="quota" :class="{ low: me.remaining <= 3 }">
              剩余 {{ me.remaining }}/{{ me.dailyLimit }}
            </span>
            <span class="user">{{ username }}</span>
            <button class="new-btn primary" :disabled="loading" @click="newConversation">＋ 新对话</button>
            <button class="new-btn" @click="logout">退出</button>
            <button class="rail-toggle" title="对话历史" @click="histOpen = !histOpen">💬</button>
          </div>
        </header>

        <div ref="listRef" class="list">
          <div v-if="messages.length === 0" class="empty">
            <div class="empty-icon">💡</div>
            <p>先上传文档，再问它文档里的内容</p>
            <p class="empty-sub">支持多轮追问 · 回答会标注来源</p>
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
          <button class="send-btn" :disabled="loading || !input.trim()" @click="send">
            {{ loading ? '生成中…' : '发送' }}
          </button>
        </div>
      </div>

      <!-- 右栏：对话历史 -->
      <aside class="rail rail-right" :class="{ open: histOpen }">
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
      </aside>
    </div>
  </div>
</template>

<style scoped>
/* ===== 渐变背景上的居中圆角卡片，内含三栏 ===== */
.app {
  height: 100vh;
  padding: 16px;
  display: flex;
  justify-content: center;
}
.shell {
  position: relative;
  width: 100%;
  max-width: 1500px;
  display: flex;
  background: #fff;
  border-radius: 18px;
  box-shadow: 0 16px 50px rgba(31, 41, 99, 0.12);
  overflow: hidden;
}

/* 两侧栏 */
.rail {
  flex-shrink: 0;
  background: #fbfcfe;
  display: flex;
  flex-direction: column;
}
.rail-left {
  width: 236px;
  border-right: 1px solid #eef0f5;
}
.rail-right {
  width: 264px;
  border-left: 1px solid #eef0f5;
}

/* 中栏聊天 */
.chat {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
  background: #fff;
}

/* 顶栏 */
.header {
  padding: 14px 22px;
  border-bottom: 1px solid #eef0f5;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  background: linear-gradient(180deg, #ffffff, #fbfcfe);
}
.brand {
  font-weight: 700;
  font-size: 15px;
  letter-spacing: 0.2px;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  background: linear-gradient(90deg, #4c6ef5, #7048e8);
  -webkit-background-clip: text;
  background-clip: text;
  color: transparent;
}
.brand-dot {
  -webkit-text-fill-color: initial;
}
.header-right {
  display: flex;
  align-items: center;
  gap: 10px;
}
.quota {
  font-size: 12px;
  font-weight: 600;
  color: #2f9e44;
  background: #ebfbee;
  padding: 4px 11px;
  border-radius: 20px;
}
.quota.low {
  color: #e8590c;
  background: #fff4e6;
}
.user {
  font-size: 13px;
  color: #667085;
}
.new-btn {
  font-size: 13px;
  padding: 6px 13px;
  border: 1px solid #e3e6ef;
  border-radius: 8px;
  background: #fff;
  color: #495057;
  cursor: pointer;
  transition: all 0.15s;
}
.new-btn:hover {
  border-color: #c9cfdd;
  background: #f8f9fc;
}
.new-btn.primary {
  border: none;
  color: #fff;
  background: linear-gradient(135deg, #4c6ef5, #6a45e0);
  box-shadow: 0 2px 8px rgba(76, 110, 245, 0.3);
}
.new-btn.primary:hover {
  filter: brightness(1.05);
  background: linear-gradient(135deg, #4c6ef5, #6a45e0);
}
.new-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

/* 消息列表 */
.list {
  flex: 1;
  overflow-y: auto;
  padding: 24px 22px;
}
.empty {
  text-align: center;
  margin-top: 12%;
  color: #98a2b3;
}
.empty-icon {
  font-size: 42px;
  margin-bottom: 10px;
}
.empty-sub {
  font-size: 12px;
  margin-top: 6px;
  color: #b0b7c3;
}
.row {
  display: flex;
  margin-bottom: 16px;
}
.row.user {
  justify-content: flex-end;
}
.bubble {
  max-width: 78%;
  padding: 11px 15px;
  border-radius: 14px;
  line-height: 1.65;
  word-break: break-word;
  font-size: 14.5px;
}
.row.user .bubble {
  background: linear-gradient(135deg, #4c6ef5, #6a45e0);
  color: #fff;
  white-space: pre-wrap;
  border-bottom-right-radius: 4px;
  box-shadow: 0 3px 10px rgba(76, 110, 245, 0.25);
}
.row.assistant .bubble {
  background: #f5f7fa;
  color: #1f2329;
  border: 1px solid #eef0f5;
  border-bottom-left-radius: 4px;
}
.cursor {
  animation: blink 1s steps(1) infinite;
  color: #4c6ef5;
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
  margin-top: 10px;
  font-size: 12px;
  color: #868e96;
}
.src-tag {
  display: inline-block;
  background: #eef2ff;
  color: #4c6ef5;
  padding: 2px 9px;
  border-radius: 20px;
  margin: 2px 6px 2px 0;
  font-weight: 500;
}

/* 输入区 */
.input-bar {
  display: flex;
  gap: 10px;
  padding: 14px 22px 18px;
  border-top: 1px solid #eef0f5;
}
textarea {
  flex: 1;
  resize: none;
  height: 50px;
  padding: 13px 14px;
  border: 1px solid #e3e6ef;
  border-radius: 12px;
  font-family: inherit;
  font-size: 14px;
  outline: none;
  transition: border-color 0.15s, box-shadow 0.15s;
}
textarea:focus {
  border-color: #4c6ef5;
  box-shadow: 0 0 0 3px rgba(76, 110, 245, 0.12);
}
.send-btn {
  padding: 0 24px;
  border: none;
  border-radius: 12px;
  background: linear-gradient(135deg, #4c6ef5, #6a45e0);
  color: #fff;
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
  box-shadow: 0 3px 10px rgba(76, 110, 245, 0.3);
  transition: filter 0.15s;
}
.send-btn:hover:not(:disabled) {
  filter: brightness(1.05);
}
.send-btn:disabled {
  background: #c3cbe6;
  box-shadow: none;
  cursor: not-allowed;
}

/* 对话历史侧栏 */
.conv-section {
  flex: 1;
  display: flex;
  flex-direction: column;
  padding: 18px 12px 10px;
  overflow: hidden;
}
.side-title {
  font-weight: 700;
  font-size: 13px;
  color: #344054;
  margin-bottom: 12px;
  padding: 0 6px;
  letter-spacing: 0.3px;
}
.conv-list {
  flex: 1;
  overflow-y: auto;
  list-style: none;
}
.conv-item {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 9px 11px;
  border-radius: 10px;
  cursor: pointer;
  font-size: 13px;
  color: #475467;
  margin-bottom: 2px;
  transition: background 0.12s;
}
.conv-item:hover {
  background: #f0f3f9;
}
.conv-item.active {
  background: linear-gradient(135deg, #eef2ff, #f3efff);
  color: #4c3bd8;
  font-weight: 600;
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
  color: #b0b7c3;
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
  color: #98a2b3;
  text-align: center;
  margin-top: 24px;
}

/* 抽屉切换按钮 / 遮罩：桌面隐藏 */
.rail-toggle,
.rail-overlay {
  display: none;
}

/* 细滚动条 */
.list::-webkit-scrollbar,
.conv-list::-webkit-scrollbar {
  width: 7px;
}
.list::-webkit-scrollbar-thumb,
.conv-list::-webkit-scrollbar-thumb {
  background: #d7dbe6;
  border-radius: 4px;
}
.list::-webkit-scrollbar-thumb:hover {
  background: #c2c8d6;
}

/* ===== 移动端（≤720px）：两侧栏变抽屉 ===== */
@media (max-width: 720px) {
  .app {
    padding: 0;
  }
  .shell {
    border-radius: 0;
    box-shadow: none;
  }
  .rail {
    position: fixed;
    top: 0;
    height: 100vh;
    z-index: 30;
    transition: transform 0.25s ease;
    box-shadow: 0 0 24px rgba(0, 0, 0, 0.18);
  }
  .rail-left {
    left: 0;
    transform: translateX(-100%);
  }
  .rail-right {
    right: 0;
    transform: translateX(100%);
  }
  .rail.open {
    transform: translateX(0);
  }
  .rail-overlay {
    display: block;
    position: fixed;
    inset: 0;
    background: rgba(15, 23, 42, 0.4);
    z-index: 20;
  }
  .rail-toggle {
    display: inline-flex;
    align-items: center;
    background: none;
    border: none;
    font-size: 18px;
    cursor: pointer;
    padding: 0;
  }
  .header {
    padding: 10px 12px;
    flex-wrap: wrap;
    gap: 6px;
  }
  .brand {
    font-size: 14px;
  }
  .header-right {
    gap: 6px;
    flex-wrap: wrap;
  }
  .user {
    display: none;
  }
  .list {
    padding: 14px 12px;
  }
  .bubble {
    max-width: 90%;
  }
  .input-bar {
    padding: 10px 12px;
    gap: 8px;
  }
  .send-btn {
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
