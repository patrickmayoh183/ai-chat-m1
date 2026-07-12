<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { apiFetch } from '../api'

interface Doc {
  id: number
  filename: string
  chunk_count: number
  created_at: string
}

const docs = ref<Doc[]>([])
const uploading = ref(false)
const error = ref('')
const fileInput = ref<HTMLInputElement | null>(null)

async function loadDocs() {
  const resp = await apiFetch('/api/documents')
  if (resp.ok) docs.value = await resp.json()
}

async function onFileChange(e: Event) {
  const target = e.target as HTMLInputElement
  const file = target.files?.[0]
  if (!file) return

  uploading.value = true
  error.value = ''
  try {
    const form = new FormData()
    form.append('file', file)
    // 注意：上传走 apiFetch 以带上 Authorization，但不要手动设 Content-Type，
    // 让浏览器自动带 multipart boundary。
    const resp = await apiFetch('/api/documents', { method: 'POST', body: form })
    if (!resp.ok) {
      const detail = await resp.json().catch(() => ({}))
      error.value = detail.detail || `上传失败 (${resp.status})`
    } else {
      await loadDocs()
    }
  } catch (err) {
    error.value = (err as Error).message
  } finally {
    uploading.value = false
    if (fileInput.value) fileInput.value.value = ''
  }
}

async function removeDoc(id: number) {
  await apiFetch(`/api/documents/${id}`, { method: 'DELETE' })
  await loadDocs()
}

onMounted(loadDocs)
</script>

<template>
  <aside class="panel">
    <div class="panel-title">📁 知识库</div>

    <label class="upload-btn" :class="{ disabled: uploading }">
      {{ uploading ? '处理中…' : '+ 上传文档' }}
      <input
        ref="fileInput"
        type="file"
        accept=".pdf,.md,.txt,.markdown"
        :disabled="uploading"
        hidden
        @change="onFileChange"
      />
    </label>
    <p class="hint">支持 PDF / Markdown / TXT</p>
    <p v-if="error" class="error">{{ error }}</p>

    <ul class="doc-list">
      <li v-for="d in docs" :key="d.id" class="doc-item">
        <div class="doc-info">
          <span class="doc-name" :title="d.filename">{{ d.filename }}</span>
          <span class="doc-meta">{{ d.chunk_count }} 片段</span>
        </div>
        <button class="del" title="删除" @click="removeDoc(d.id)">✕</button>
      </li>
      <li v-if="docs.length === 0" class="empty">还没有文档</li>
    </ul>
  </aside>
</template>

<style scoped>
.panel {
  width: 100%;
  flex: 1 1 45%;
  min-height: 140px;
  overflow: hidden;
  padding: 16px;
  display: flex;
  flex-direction: column;
  background: #fafbfc;
}
.panel-title {
  font-weight: 600;
  margin-bottom: 12px;
}
.upload-btn {
  display: block;
  text-align: center;
  padding: 9px;
  background: #4c6ef5;
  color: #fff;
  border-radius: 8px;
  cursor: pointer;
  font-size: 14px;
}
.upload-btn.disabled {
  background: #b5c0f0;
  cursor: not-allowed;
}
.hint {
  font-size: 12px;
  color: #9aa0a6;
  margin: 8px 0;
}
.error {
  font-size: 12px;
  color: #e03131;
  margin: 6px 0;
}
.doc-list {
  list-style: none;
  margin-top: 8px;
  flex: 1;
  min-height: 0;
  overflow-y: auto;
}
.doc-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px;
  border-radius: 6px;
  margin-bottom: 6px;
  background: #fff;
  border: 1px solid #eee;
}
.doc-info {
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.doc-name {
  font-size: 13px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.doc-meta {
  font-size: 11px;
  color: #9aa0a6;
}
.del {
  border: none;
  background: transparent;
  color: #adb5bd;
  cursor: pointer;
  font-size: 13px;
}
.del:hover {
  color: #e03131;
}
.empty {
  font-size: 13px;
  color: #9aa0a6;
  text-align: center;
  margin-top: 20px;
}
</style>
