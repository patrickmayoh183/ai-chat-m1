# AI Chat · RAG 知识库助手（M1 → M5）

## 当前 ECS 原生部署

当前 ECS 已使用 systemd 运行 Java 网关、FastAPI、PostgreSQL 18＋pgvector 和 Caddy；保留现有原生 Nacos、Redis，以及 `pulse.ldjava.com` 的 PulseOps 站点。部署路径、端口、备份和验收说明见 **[原生部署文档](deploy/native/README.md)**。

旧 RDS 已释放且无备份，本次经用户确认使用新空库重新开始。2026-10-21，流式请求结束后的 Spring Security `ERROR`/`ASYNC` 鉴权修复已部署到 ECS：13 项本地回归和公网完整 RAG 业务验收 21/21 通过，两轮流式回答均收到 `[DONE]` 并正常结束；本次新网关进程的部署验收日志窗口内未检出鉴权或响应已提交异常，详情与观察范围见原生部署文档。2026-10-20 已完成 Docker 卸载，原 `/var/lib/docker` 镜像与数据卷目录保留、未清空。下面保留 M1—M5 说明和历史 Docker 部署章节作为开发参考，不代表当前 ECS 的部署方式。

一个 **Vue + Spring Boot + FastAPI + 大模型** 的全栈 AI 应用（Java 后端 + Python AI + Vue 前端三线交汇）。
- **M1**：打通「前端 ↔ Python 后端 ↔ 大模型」流式对话闭环
- **M2**：接入 **RAG** —— 上传文档 → 切分 → Embedding → 存 pgvector → 提问时先检索再回答，并标注**来源**
- **M3**：**多轮对话记忆** + **追问改写** + **召回重排(Rerank)** + **Markdown 渲染/代码高亮**
- **M4**：**Spring Boot 网关** —— 用户体系 + **JWT 鉴权** + **每日配额**，网关鉴权/限额后转发给 FastAPI（体现 Java 基本盘）
- **M5（历史容器化阶段）**：**全部容器化** —— 四服务 Docker 化，连接外部 RDS PostgreSQL，Caddy 提供域名 HTTPS 入口

> 当前 ECS 部署与运维请看 **[原生部署文档](deploy/native/README.md)**；**[§0 Docker 一键部署](#0一键部署docker本地历史参考)** 仅供本地试运行和历史方案参考；本地分服务开发调试看后面的分步启动。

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
│   ├── rebuild_embeddings.py # 保留原文与 ID 的向量模型迁移工具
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

## 0.一键部署（Docker，本地/历史参考）

装好 Docker + Docker Compose 后，在项目根目录：

```bash
cp .env.example .env        # 仅首次部署：填入模型密钥、RDS 连接信息，并修改 JWT_SECRET
docker compose up -d --build
```

当前 `Caddyfile` 的入口是 **https://assistant.ai.ldjava.com/**。首次部署前，请确认域名解析到 ECS，安全组允许 80/443，RDS 白名单允许 ECS 访问；使用其他域名时同步修改 `Caddyfile`。

根目录 Compose 编排四个应用容器，数据库使用外部 RDS PostgreSQL：
```
Caddy(80/443) ──► web(nginx:80) ──► gateway(spring:8080) ──► ai(fastapi:8000)
                                        │                       │
                                        └──── RDS PostgreSQL ────┘
                                               + pgvector
```
- 只有 Caddy 对外暴露 80/443；web/gateway/ai 通过容器内网和**服务名**通信。
- 根目录 Compose 不创建数据库容器；RDS 需要预先建好数据库并启用 `vector` 扩展，连接信息通过根目录 `.env` 配置。
- `backend/docker-compose.yml` 是本地开发用的 pgvector 数据库配置，与生产根目录 Compose 分开。
- Nginx 已对 `/api` 关闭缓冲以支持 **SSE 流式**，并放开 20M 上传。

常用命令：
```bash
docker compose logs -f gateway     # 看某服务日志
docker compose stop                # 停止应用容器，保留容器和卷
docker compose up -d               # 启动应用容器
```

### 部署到云服务器
1. 服务器安装 Docker + Compose，开放安全组 **80/443**，完成域名解析。
2. 准备带 `vector` 扩展的 RDS PostgreSQL，将 ECS 内网地址加入 RDS 白名单。
3. 首次部署复制 `.env.example` 为 `.env`，填写密钥和 RDS 连接信息（**务必更换 JWT_SECRET**）；已有部署直接修改原 `.env`，保留其他配置。
4. `docker compose up -d --build`，通过 Caddy 配置的域名访问。

### 当前模型与已有知识库升级

当前配置使用阿里云百炼北京地域的 OpenAI 兼容接口：

| 用途 | 配置 | 值 |
|------|------|----|
| 对话与追问改写 | `MODEL_NAME` | `qwen3.8-27b` |
| 向量模型 | `EMBEDDING_MODEL` | `qwen3.7-text-embedding-flash` |
| 向量维度 | `EMBEDDING_DIM` | `1024` |
| 每批向量化片段数 | `EMBED_BATCH` | `20` |
| 千问思考模式 | `QWEN_ENABLE_THINKING` | `false` |

官方模型说明：[qwen3.8-27b](https://help.aliyun.com/zh/model-studio/qwen3-8-27b)、[qwen3.7-text-embedding-flash](https://help.aliyun.com/zh/model-studio/qwen3-7-text-embedding-flash)。免费额度是否剩余、是否到期，以及模型是否已开通，以你账户的百炼控制台为准；切换模型不保证获得新的免费额度。

修改仓库 `.env.example` **不会修改 ECS 上已有的 `.env`**。对已有知识库，即使新旧模型都输出 1024 维，向量也属于不同语义空间，必须重新向量化；只修改模型名会让旧文档向量与新问题向量无法正确比较。

程序会记录并校验知识库的向量模型身份。存在未迁移的旧数据或模型身份不一致时，新的 AI 服务会拒绝启动或检索，避免混用不同模型的向量。`backend/rebuild_embeddings.py` 保留 `documents`、`chunks` 的原文与 ID，默认只预览统计；加 `--apply` 后才调用新模型，全部向量生成成功后再原子替换数据库向量。迁移会消耗新向量模型的额度，耗时取决于片段数量和接口限流。

ECS 上已有部署按以下顺序更新，在项目根目录执行：

1. 在 RDS 控制台完成备份，并确认可以恢复。
2. 更新项目代码，直接编辑服务器原 `.env` 中的以下五项，保留 API Key、RDS、JWT 等其他配置：

   ```dotenv
   MODEL_NAME=qwen3.8-27b
   EMBEDDING_MODEL=qwen3.7-text-embedding-flash
   EMBEDDING_DIM=1024
   EMBED_BATCH=20
   QWEN_ENABLE_THINKING=false
   ```

3. 构建新 AI 镜像，再暂停 AI 服务，防止重建期间有新的上传或检索：

   ```bash
   docker compose build ai
   docker compose stop ai
   ```

4. 预览迁移计划。此命令不调用模型、不替换向量；确认文档与片段统计符合预期：

   ```bash
   docker compose run --rm --no-deps ai python rebuild_embeddings.py
   ```

5. 执行重建；只有所有片段都成功生成新向量后，才在事务中完成替换：

   ```bash
   docker compose run --rm --no-deps ai python rebuild_embeddings.py --apply
   ```

6. 迁移成功后启动 AI 服务，检查日志，再验证已有文档问答：

   ```bash
   docker compose up -d --no-deps ai
   docker compose logs --tail=100 ai
   ```

此流程只构建、停止和启动 `ai`，其余容器继续运行；迁移期间 AI 问答与上传暂不可用。若迁移失败，先排查日志和额度后重试；原向量会保留，不能在新旧模型混用的状态下恢复请求。请勿使用 `docker compose down -v` 或删除数据库/表来切换模型；这既不能迁移 RDS 中的向量，还可能删除其他持久化数据或 Caddy 证书卷。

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
| qwen3.7-text-embedding-flash (通义，当前配置) | 1024 |
| text-embedding-v3 (通义，旧模型) | 1024 |
| nomic-embed-text (Ollama) | 768 |

更换 Embedding 模型时，**即使维度相同也必须重建向量**。本次脚本仅支持已有字段和目标配置均为 1024 维：先备份，再使用 `python rebuild_embeddings.py` 预览、`python rebuild_embeddings.py --apply` 重建，不删除表或数据卷。若需要切换为其他维度，应另外规划字段、索引和向量数据的迁移，本脚本会拒绝自动改变维度。本地运行脚本前需要在 `backend/.env` 中设置目标模型及数据库连接，迁移时暂停 FastAPI 服务。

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
