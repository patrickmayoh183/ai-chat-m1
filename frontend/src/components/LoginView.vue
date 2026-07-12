<script setup lang="ts">
import { ref } from 'vue'
import { login, register } from '../api'

const emit = defineEmits<{ (e: 'authed'): void }>()

const mode = ref<'login' | 'register'>('login')
const user = ref('')
const pass = ref('')
const error = ref('')
const busy = ref(false)

async function submit() {
  error.value = ''
  if (!user.value.trim() || !pass.value) {
    error.value = '请输入用户名和密码'
    return
  }
  busy.value = true
  try {
    if (mode.value === 'login') await login(user.value.trim(), pass.value)
    else await register(user.value.trim(), pass.value)
    emit('authed')
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="wrap">
    <div class="card">
      <h2>🤖 AI 知识库助手</h2>
      <p class="sub">{{ mode === 'login' ? '登录以继续' : '创建一个新账号' }}</p>

      <input v-model="user" placeholder="用户名" @keydown.enter="submit" />
      <input v-model="pass" type="password" placeholder="密码（≥6位）" @keydown.enter="submit" />

      <p v-if="error" class="error">{{ error }}</p>

      <button :disabled="busy" @click="submit">
        {{ busy ? '请稍候…' : mode === 'login' ? '登录' : '注册并登录' }}
      </button>

      <p class="switch">
        {{ mode === 'login' ? '还没有账号？' : '已有账号？' }}
        <a @click="mode = mode === 'login' ? 'register' : 'login'">
          {{ mode === 'login' ? '去注册' : '去登录' }}
        </a>
      </p>
    </div>
  </div>
</template>

<style scoped>
.wrap {
  height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
}
.card {
  width: 320px;
  padding: 32px;
  border: 1px solid #eee;
  border-radius: 12px;
  box-shadow: 0 4px 24px rgba(0, 0, 0, 0.05);
  text-align: center;
}
h2 {
  margin-bottom: 4px;
}
.sub {
  color: #868e96;
  font-size: 14px;
  margin-bottom: 20px;
}
input {
  width: 100%;
  padding: 11px 12px;
  margin-bottom: 12px;
  border: 1px solid #dcdfe6;
  border-radius: 8px;
  font-size: 14px;
  outline: none;
}
input:focus {
  border-color: #4c6ef5;
}
.error {
  color: #e03131;
  font-size: 13px;
  margin-bottom: 12px;
}
button {
  width: 100%;
  padding: 11px;
  border: none;
  border-radius: 8px;
  background: #4c6ef5;
  color: #fff;
  font-size: 14px;
  cursor: pointer;
}
button:disabled {
  background: #b5c0f0;
}
.switch {
  margin-top: 16px;
  font-size: 13px;
  color: #868e96;
}
.switch a {
  color: #4c6ef5;
  cursor: pointer;
}
</style>
