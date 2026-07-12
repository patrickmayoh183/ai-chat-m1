# AI Chat · RAG 知识库助手（M1 → M5）

一个 **Vue + Spring Boot + FastAPI + 大模型** 的全栈 AI 应用（Java 后端 + Python AI + Vue 前端三线交汇）。
- **M1**：打通「前端 ↔ Python 后端 ↔ 大模型」流式对话闭环
- **M2**：接入 **RAG** —— 上传文档 → 切分 → Embedding → 存 pgvector → 提问时先检索再回答，并标注**来源**
- **M3**：**多轮对话记忆** + **追问改写** + **召回重排(Rerank)** + **Markdown 渲染/代码高亮**
- **M4**：**Spring Boot 网关** —— 用户体系 + **JWT 鉴权** + **每日配额**，网关鉴权/限额后转发给 FastAPI（体现 Java 基本盘）
- **M5（当前）**：**全部容器化** —— 四服务 Docker 化，一份 `docker-compose.yml` + Nginx 反代，一条命令上线

> 想一键跑起来看效果，直接看 **[§0 一键部署（Docker）](#0一键部署docker推荐)**；想本地分服务开发调试，看后面的分步启动。

## 架构（M4）
```
Vue(5173) ──► Spring Boot 网关(8080)  ──►  FastAPI AI 服务(8000)  ──►  pgvector(5432)
              鉴权 / 配额 / 转发            RAG / Embedding / 大模型
```
前端只跟 Spring Boot 打交道；FastAPI 藏在网关后面。用户/用量表和文档/向量表共用同一个 PostgreSQL。

```
ai-chat-m1/
├── backend/                # FastAPI（Python）· AI/RAG 服务
│   ├── main.py  db.py  rag.py  rerank.py
│   ├── docker-compose.yml  # 一键起 pgvector 数据库
│   └── requirements.txt  .env.example
├── backend-java/           # Spring Boot（Java 17）· 鉴权/配额/网关
│   ├── pom.xml
│   └── src/main/
│       ├── resources/application.yml
│       └── java/com/example/ragauth/
│           ├── security/   # JwtService, JwtAuthFilter, SecurityConfig
│           ├── user/       # User, AuthController/Service, DTO
│           ├── quota/      # Usage, QuotaService(每日限额)
│           └── proxy/      # AiProxyController(流式转发+配额拦截)
└── frontend/               # Vue 3 + TS + Vite
    └── src/
        ├── App.vue                 # 聊天 + Markdown + 配额展示 + 登录门
        ├── api.ts                  # token 管理 + 带鉴权的 fetch/SSE
        ├── markdown.ts             # markdown-it + highlight.js
        └── components/             # DocumentPanel, LoginView
```

RAG 流程（M3 增强版）：
```
上传文档 → 解析(PDF/MD/TXT) → 切分(chunk+overlap) → Embedding → 存入 pgvector
提问 → [有历史则先"追问改写"成独立问题] → 向量召回 CANDIDATE_K 候选
      → 重排(Rerank)精排取 Top-K → 拼进 Prompt(带最近对话历史)
      → 大模型流式生成(Markdown) → 标注来源
```

### M3 三个增强点说明
- **多轮记忆**：前端把之前的对话作为 `history` 一起发给后端，模型能理解上下文。
- **追问改写(Query Condensing)**：像"它的缺点是？"这种带指代的追问，先用 LLM 结合历史改写成"RAG 的缺点是？"再去检索，大幅提升多轮检索命中率（前端会显示改写后的问题）。
- **重排序(Rerank)**：向量召回追求"广"（先取 20 条），重排追求"准"（精排出 4 条）。默认 `keyword` 混合重排（向量分 + 关键词重合度，零配置）；要更强可切 `api` 用专业 rerank 模型。

---

## 0.一键部署（Docker，推荐）

装好 Docker + Docker Compose 后，在项目根目录：

```bash
cp .env.example .env        # 填入 OPENAI_API_KEY、改 JWT_SECRET、确认 EMBEDDING_DIM
docker compose up -d --build
```

打开 **http://localhost:8088** ，注册账号即可使用。

这份 compose 会编排四个容器：
```
web(nginx:8088) ──► gateway(spring:8080) ──► ai(fastapi:8000) ──► db(pgvector:5432)
   前端+反代          鉴权/配额/网关            RAG/大模型            向量库
```
- 只有 `web` 对外暴露 8088；gateway/ai/db 都在内网，互相用**服务名**通信。
- `db` 带健康检查，`ai`/`gateway` 会等它就绪再启动；数据存在 `pgdata` 卷里。
- Nginx 已对 `/api` 关闭缓冲以支持 **SSE 流式**，并放开 20M 上传。

常用命令：
```bash
docker compose logs -f gateway     # 看某服务日志
docker compose down                # 停止（保留数据卷）
docker compose down -v             # 停止并清库（换 Embedding 维度时用）
```

### 部署到云服务器
1. 服务器装 Docker + Compose，开放安全组 **8088**（或改成 80）。
2. 拉代码、`cp .env.example .env` 填好密钥（**务必换 JWT_SECRET**）。
3. `docker compose up -d --build`，访问 `http://服务器IP:8088`。
4. 生产建议：前面再挂一层带 HTTPS 的 Nginx/Caddy，把 8088 映射到 80/443 并配域名证书。

---

# 本地开发（分服务启动）

> 下面是不走 Docker、逐个服务本地跑的方式，适合开发调试。

## 一、起数据库（pgvector）

需要 Docker。

```bash
cd backend
docker compose up -d      # 启动带 pgvector 的 PostgreSQL（端口 5432）
```

> 没有 Docker？也可自己装 PostgreSQL 后执行 `CREATE EXTENSION vector;`，并把连接串填进 `.env` 的 `DATABASE_URL`。

---

## 二、起后端

需要 Python 3.9+。

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate            # Windows；macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

copy .env.example .env             # macOS/Linux: cp .env.example .env
# 编辑 .env：填 API Key、选模型、确认 EMBEDDING_DIM 与 Embedding 模型维度一致

python main.py                     # http://localhost:8000
```

启动时会自动建表。验证：http://localhost:8000/api/health 、文档 http://localhost:8000/docs 。

### ⚠️ 关键：Embedding 维度要对齐
`.env` 里 `EMBEDDING_DIM` 必须等于所选 Embedding 模型的实际输出维度，否则建表/插入会报错：

| Embedding 模型 | EMBEDDING_DIM |
|----------------|---------------|
| text-embedding-3-small (OpenAI) | 1536 |
| text-embedding-v3 (通义) | 1024 |
| nomic-embed-text (Ollama) | 768 |

改了维度后，需重建表（`docker compose down -v` 清库再重启，或手动 DROP 表）。

### 零成本本地方案（Ollama）
```bash
ollama pull qwen2.5              # 对话模型
ollama pull nomic-embed-text    # Embedding 模型
```
`.env` 设：`OPENAI_BASE_URL=http://localhost:11434/v1`、`MODEL_NAME=qwen2.5`、
`EMBEDDING_MODEL=nomic-embed-text`、`EMBEDDING_DIM=768`，API Key 随便填。

---

## 三、起 Spring Boot 网关（M4 新增）

需要 JDK 17+ 和 Maven。复用同一个 PostgreSQL（务必先起数据库）。

```bash
cd backend-java
mvn spring-boot:run                # http://localhost:8080
```

启动时 JPA 自动建 `users` / `usage_log` 表（不影响 FastAPI 的 documents/chunks）。
可选环境变量：`JWT_SECRET`（生产必改）、`DAILY_LIMIT`（默认 50）、`AI_BASE_URL`（默认 http://localhost:8000）。

> 首次使用：前端注册一个账号即可（密码≥6位）。

## 四、起前端

需要 Node.js 18+。

```bash
cd frontend
npm install
npm run dev                        # http://localhost:5173
```

> 启动顺序：**pgvector → FastAPI(8000) → Spring Boot(8080) → 前端(5173)**。

---

## 五、验证清单

- [ ] 四个服务按顺序启动：pgvector / FastAPI / Spring Boot / 前端
- [ ] 打开前端出现**登录页**，注册一个账号后进入主界面
- [ ] 右上角显示**剩余配额** `剩余 N/50`
- [ ] 上传 PDF/MD/TXT，提问文档内容，回答正确且**显示来源**（说明请求经网关鉴权后转发成功）
- [ ] 每问一次，剩余配额 **-1**
- [ ] 把 `DAILY_LIMIT` 设成 2 重启网关，问到第 3 次时返回**配额用完**提示（429）
- [ ] 点"退出"清除登录态，需重新登录
- [ ] 不带 token 直接访问 http://localhost:8080/api/documents 返回 **401/403**

全部通过 = M4 完成 ✅

---

## 六、项目完成 🎉

M1→M5 全部完成，这已是一个**可上线的全栈 AI 应用**：
- 前端 Vue 3 + TS + Vite（多轮聊天、Markdown、鉴权、配额展示）
- Java 网关 Spring Boot（用户体系、JWT、配额、AI 代理）
- Python AI 服务 FastAPI（RAG：解析/切分/Embedding/召回/重排/流式）
- pgvector 向量库 + 大模型
- 全容器化，`docker compose up` 一键上线

**面试讲解重点**见《AI全栈应用_实战蓝图.md》第六节；进阶加分项（混合检索、Agent、多格式文档等）见第七节。
