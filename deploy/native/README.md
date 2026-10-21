# ECS 原生部署与运维

适用环境：Alibaba Cloud Linux 3、systemd、原生 PostgreSQL 18＋pgvector。此目录包含部署模板和手动执行的备份脚本；仅查看这些文件不会自动安装软件、修改数据库或停止旧容器。

本次已由用户确认：旧 RDS PostgreSQL 实例已释放且没有备份，接受使用新空库重新开始。原账号、会话和知识库不会恢复；不要把新空库验收描述为旧数据迁移成功。现有 Nacos 实际使用本机 Derby，并非外部 MySQL；Nacos 和 Redis 均为原生运行，本次保留原进程、配置和数据，不安装替代服务，不修改或重启它们。Nacos 是已有手工启动的原生进程，没有 systemd 开机自启动；Redis 为 `active/disabled`，迁移前记录也是 disabled，当前没有其他有效启动入口。这是两项既有自启动风险，本次未改动；后续重启 ECS 前须另行规划启动方式和 Derby 数据保护。PostgreSQL、AI、Java 网关、Caddy、PulseOps 五个迁移/适配服务均为 `active/enabled`，不能把 Redis 也描述为已启用自启动。

## 当前验收记录

2026-10-20，`ai-chat-ai`、`ai-chat-gateway`、`ai-chat-caddy` 和 PostgreSQL 18 已原生运行。外网完整 RAG 验收 21/21 通过：测试文档切成 3 个片段、向量为 1024 维；首轮回答命中文档独有校验码且带来源；追问完成改写并正确回答 37 分钟；4 条会话消息持久化、问答配额增加 2 次，测试文档和会话已清理。

`https://assistant.ai.ldjava.com/` 和 `https://pulse.ldjava.com/` 两个站点入口均返回 HTTP 200。PulseOps 已保留原数据、将监听改为 `127.0.0.1:18080`，其原生服务配置中的 Docker 依赖已移除；原生 Caddy 同时保留 PulseOps 站点及原有全部 `header_up` 配置。入口 200 不等于 PulseOps 所有业务功能已逐项验收。

2026-10-20，备份确认与原生服务验收完成后，受控一次性卸载任务执行成功（退出码 0）：`docker-ce`、`docker-ce-cli`、`docker-ce-rootless-extras`、`containerd.io`、`docker-buildx-plugin`、`docker-compose-plugin` 六个软件包均已移除。PostgreSQL、AI、Java 网关、Caddy、PulseOps 和 Redis 六个 systemd 服务保持 active，两个 HTTPS 站点再次返回 200；Nacos 原进程保持运行，未重启。旧 `/var/lib/docker` 下的镜像与数据卷目录保留、未清空，不代表旧容器仍在运行，也不代表已经释放这些目录占用的磁盘空间。

2026-10-20 迁移验收时曾发现：完整业务检查通过，但流式响应结束后仍出现 Spring Security `ERROR`/`ASYNC` 派发相关 `AccessDenied` 日志。此问题已在 2026-10-21 完成下述修复上线和限定窗口内的日志核验；历史异常日志未被删除，也不把本次结果表述为所有历史或未来请求均无异常。

## 流式鉴权修复：已上线并验证

2026-10-20，本地以原安全配置运行同一组 13 项回归测试，真实复现了 SSE 完成后的 `AccessDeniedException`、响应已提交异常和错误状态被二次鉴权覆盖。修复后 13/13 通过，`mvn verify` 生成了新网关 JAR。北京时间 2026-10-21 20:36 左右，先将旧 JAR 备份至 ECS 的 `/root/ai-chat-stream-fix-20261021-2035`，再原子替换程序，仅重启 `ai-chat-gateway`。新进程 PID 为 `442803`，验收时 `NRestarts=0`；新 JAR 的 SHA-256 为 `92FA900703676B33CED8F18B7E787EAA2CCCAD18725A55CE1AE649EEF6E09EF5`。没有修改数据库、模型、环境文件或 JWT 密钥，也没有重启 AI、PostgreSQL、Caddy、PulseOps、Nacos 或 Redis；Nacos、Redis 仍为原 PID `51543`、`20002`。

修复仅涉及 `SecurityConfig` 和 `JwtAuthFilter`：显式共享 `RequestAttributeSecurityContextRepository`，JWT 验证成功后创建独立 `SecurityContext` 并调用 `saveContext`。身份仅在同一 HTTP 请求内供后续 ASYNC/ERROR 派发恢复，不创建 HttpSession，不跨请求保存登录状态；不放行派发类型或 `/error` 路径，原 `anyRequest().authenticated()` 规则保持不变。非法令牌仍被拒绝，仓库保存异常不会被误当作非法令牌吞掉。

回归测试包括 9 项 MockMvc/过滤链测试和 4 项真实 Tomcat/HTTP 测试：完整 SSE 及最终 ASYNC、ERROR 身份和原错误状态、普通请求与新 ASYNC/ERROR 派发仍需鉴权、过期/非法令牌、不同用户隔离、无 Session/JSESSIONID、配额只消费一次。测试使用本机伪 AI 和测试专用签名，不访问真实模型 API 或数据库，也不消耗千问额度。

```powershell
cd backend-java
mvn verify
```

上线后通过真实 HTTPS 再次完成完整 RAG 验收，21/21 通过：专用测试文档生成 3 个片段，回答命中文档独有内容并带来源；两轮 SSE 都收到 `[DONE]` 和正常 EOF，追问改写、4 条消息持久化及配额增加 2 次均通过。仅精确清理本次测试文档 `2` 和会话 `2`，专用账号 `e2e_20261021_203729_5664c7` 保留；不记录其密码或 JWT。两个 HTTPS 站点入口仍为 200。此次是公网 API 业务验收，不代表已逐项完成浏览器界面或 PulseOps 全部业务验收。

[`check-gateway-logs.py`](check-gateway-logs.py) 按新进程 PID 和起点时间只读汇总 journal，不打印原始日志或凭据。部署验收窗口为北京时间 `2026-10-21 20:36:16—20:38:56`（epoch `1792586176—1792586336`），新 PID 共扫描 36 条日志；鉴权拒绝、响应已提交、Servlet 异常、传输异常及 `ERROR` 消息命中计数均为 0。测试窗口起点为 `20:37:16`（epoch `1792586236`），至同一验收终点没有新增网关日志。这证明本次真实流式验收后未观察到原有鉴权异常，并不承诺后续永远无异常，也不表示全历史日志无异常。

后续同类网关更新仍应先保留旧 JAR、校验新包哈希，原子替换并仅重启网关，再验证真实流式请求及最终异步派发后的限定日志窗口；失败则恢复旧 JAR。机制参考：[Spring Security 请求级上下文与显式保存](https://docs.spring.io/spring-security/reference/servlet/authentication/persistence.html)。

## 路径、进程和端口

| 项目 | 设置 |
| --- | --- |
| Python | Python 3.11，虚拟环境 `/opt/ai-chat-m1/venv` |
| AI 服务 | `ragapp` 用户；`/opt/ai-chat-m1/current/backend`；仅监听 `127.0.0.1:8000`；单 worker |
| Java 网关 | `ragapp` 用户；`/opt/ai-chat-m1/current/backend-java/app.jar`；仅监听 `127.0.0.1:18081` |
| Java 运行时 | `/usr/bin/java`，复用现有 Java 21；不修改系统 alternatives，不影响 Nacos |
| 前端 | `/opt/ai-chat-m1/current/frontend/dist`，Caddy 直接托管 SPA |
| HTTPS | `/usr/local/bin/caddy`；`caddy` 用户；配置 `/etc/ai-chat-m1/Caddyfile`；公网 80/443 |
| PulseOps | 保留原生服务和数据；仅监听 `127.0.0.1:18080`；由 Caddy 为 `pulse.ldjava.com` 反代 |
| PostgreSQL | 服务 `postgresql-18.service`，只监听回环地址；不开放公网 5432 |
| 环境文件 | `/etc/ai-chat-m1/ai.env`、`/etc/ai-chat-m1/gateway.env`，均为 `root:root`、权限 `0600` |

网关避开 Nacos 已使用的 8080。AI 与网关都由 systemd 的系统管理器读取环境文件后降权运行，因此 `ragapp` 无须读取这些 `0600` 文件。不要把真实密钥加入仓库、systemd unit、命令行参数或日志。

## 多站点 Caddy 配置注意事项

本目录的 `Caddyfile` 是 AI 助手的单站点基础模板，并非当前服务器完整的多站点配置。**不能直接覆盖 `/etc/ai-chat-m1/Caddyfile`**，否则可能删除 `pulse.ldjava.com` 或后续添加的其他站点。更新时应先备份服务器当前配置，在其中合并目标站点变更，保留 PulseOps 的 `127.0.0.1:18080` 上游及原有 `header_up`，先 `caddy validate` 再平滑 reload，并分别检查两个域名。

PulseOps 的配置和 systemd 依赖已从旧 Docker 入口解耦。后续不要恢复对 `docker.service` 或已废弃容器服务的依赖，也不要把 PulseOps 内部端口开放到公网。

## 手动备份脚本

- [`backup-ecs.py`](backup-ecs.py)：用于卸载 Docker 前的一次性迁移备份；归档旧项目配置、容器清单和 inspect、Caddy 持久卷与二进制、Nacos 本地文件及 Redis 数据，并检查归档、Redis RDB 和校验和。它依赖旧 Docker 环境，卸载后不能当作常规备份入口。Nacos 在线文件归档不等于 Derby 的事务一致备份；脚本关于外部 MySQL 的通用提醒，不代表当前 Nacos 使用 MySQL。
- [`backup-native.py`](backup-native.py)：用于当前原生环境的即时备份；导出 `ragdb` 自定义格式快照，在独立随机命名的临时数据库中实际恢复并检查 7 张业务表和 pgvector，最后仅删除该临时验证库；同时归档原生 unit、受限环境配置、PostgreSQL 配置、TLS 数据和存在的 PulseOps 配置。它不会创建定时任务，也不会写入生产业务库。

两个脚本均要求 root、全新受限备份目录；输出归档和 inspect 可能含真实凭据、数据库内容及 TLS 私钥。只在服务器受控目录保存，不打印归档内容，不加入 Git，不直接作为聊天附件发送。备份完成后应核验脚本报告与校验和，并保留受保护的异机副本。常规原生备份脚本没有替代 Nacos/Redis 各自的持续备份方案，也没有自动备份所有应用程序文件或 PulseOps 业务数据，应按各服务实际数据目录单独安排。

本次迁移前与原生部署后的两份备份分别保留在 ECS 的 `/root/ecs-migration-backup-*`、`/root/ecs-native-backup-*` 目录，并已保存本机副本到 `C:\Users\ld\.ssh\ecs_migration_backups_20261020`。这些是私有备份位置，不是私钥或环境文件内容；访问权限须持续保持受限。

## 一次性 Docker 卸载记录

[`remove-docker.sh`](remove-docker.sh) 是本次已授权迁移的受控一次性脚本，**不是日常部署或更新命令，当前主机已卸载后不要重复执行**。它先检查迁移前/原生备份的校验和、原生数据库备份与恢复报告、六个 systemd 服务和两个 HTTPS 入口，再确认 containerd 命名空间、运行容器范围及 PulseOps 不再依赖 Docker，随后停止旧容器运行时并只卸载已列出的六个软件包，最后复核服务和站点。脚本不清空 `/var/lib/docker`，不删除应用、数据库、Nacos、Redis 或证书数据。

## 部署前置条件

1. 已备份 `/root/ai-chat-m1` 中的部署配置、真实环境文件及 Caddy 的两个持久卷；备份文件严格限制访问。
2. 已确认 Docker 只承载本项目的四个容器，原生 Nacos、Redis 的进程、端口、数据目录和开机启动方式已记录。
3. 安装 PostgreSQL 18 和 `pgvector_18`；新建专用数据库和业务角色，业务角色不授予超级用户权限。管理员预先在业务数据库启用 `vector` 扩展，业务角色具备其应用表的建表权限。
4. 本机已有 `ragapp`、`caddy` 系统用户及同名组。部署目录由 root 管理，`ragapp` 可读后端、JAR，`caddy` 可遍历父目录并读取 `frontend/dist`；不要把部署程序放在 `/root`，因为 unit 启用了 `ProtectHome=true`。
5. 本地构建好前端与 Java JAR 后上传，避免在 2G ECS 上同时执行 Maven、Node 构建和数据库操作。Java 启动参数保留 `-Xmx192m -Xss512k`；不要把 192MiB 堆上限误认为 JVM 总内存上限。
6. 使用独立 Python 3.11 venv 安装 `backend/requirements.txt`，不要替换 Alibaba Linux 的系统 Python。

PostgreSQL 初始保守参数如下，并结合实际数据量、负载和日志再调整：

```ini
listen_addresses = '127.0.0.1'
max_connections = 50
shared_buffers = 64MB
work_mem = 2MB
```

`work_mem` 是每个查询操作可能使用的内存，不是数据库总内存；连接数与并发排序/索引构建仍会影响峰值。保留现有 swap，但不能以 swap 代替容量评估。`pg_hba.conf` 只允许所需的本机角色/数据库，以 SCRAM 密码认证；不要添加公网或 `trust` 放行。

## 环境文件要求

环境文件使用 systemd `EnvironmentFile` 的 `KEY=value` 格式，不写 `export`，不依赖 shell 变量插值。需要共享的值应明确填入两个文件；不要原样使用 `${DB_HOST}` 一类 Compose 占位符。数据库 URL 中的特殊字符要按 URL 规则编码。

`ai.env` 需要包含：

- `OPENAI_API_KEY`、`OPENAI_BASE_URL`；对话模型 `MODEL_NAME=qwen3.8-27b`、`QWEN_ENABLE_THINKING=false`。
- `EMBEDDING_MODEL=qwen3.7-text-embedding-flash`、`EMBEDDING_DIM=1024`、`EMBED_BATCH=20`。若向量接口使用独立供应商，再设置对应 `EMBEDDING_API_KEY`、`EMBEDDING_BASE_URL`；留空则复用对话接口。
- `DATABASE_URL`，目标必须是新建的本机 PostgreSQL 18 业务库，主机使用 `127.0.0.1`。
- `RERANK_PROVIDER=keyword`、`CONDENSE_QUERY=true`。

`gateway.env` 需要包含：

- `SPRING_DATASOURCE_URL`、`SPRING_DATASOURCE_USERNAME`、`SPRING_DATASOURCE_PASSWORD`，与 AI 服务连接同一个本机业务库；JDBC 地址主机使用 `127.0.0.1`。
- 足够长的随机 `JWT_SECRET`（至少 32 字节），以及 `DAILY_LIMIT`。
- `AI_BASE_URL=http://127.0.0.1:8000`。
- `SPRING_SERVLET_MULTIPART_MAX_FILE_SIZE=20MB`、`SPRING_SERVLET_MULTIPART_MAX_REQUEST_SIZE=20MB`。
- `SPRING_DATASOURCE_HIKARI_MAXIMUM_POOL_SIZE=5`、`SPRING_DATASOURCE_HIKARI_MINIMUM_IDLE=1`，控制此小内存实例上的连接占用。

Caddy 对整个 HTTP 请求体限制为 20MB，multipart 边界等开销也计入，因此可上传的单个文件应略小于 20MB。AI 与网关的固定监听地址/端口在 unit 的启动参数中设置，无需暴露到公网。

新空库首次启动会初始化向量模型身份，不需要旧向量迁移。将来更换 embedding 模型仍需先备份并重建向量；维度相同也不能混用语义空间。

## HTTPS 证书及切换顺序

以下步骤保留为本次迁移的顺序参考；当前已完成原生切换和 Docker 软件包卸载，不应在日常更新时重新执行旧容器操作。

`ai-chat-caddy.service` 显式设置 `XDG_DATA_HOME=/var/lib/caddy`，所以证书数据目录是 `/var/lib/caddy/caddy`，不是默认的 `/var/lib/caddy/.local/share/caddy`。旧容器的 `/data/caddy` 应整体迁移到 `/var/lib/caddy/caddy`，保留目录结构，归属 `caddy:caddy`，私钥不可对其他用户开放。先备份，停止旧 Caddy 后做最终复制，避免两个进程同时写同一份 ACME 状态。不要依靠重新申请证书代替已有证书备份。

1. 新建空库、启用 pgvector、准备程序与环境文件，确认 Nacos/Redis 未受影响。
2. 将三个 unit 安装到 `/etc/systemd/system/`；首次安装时将 AI 站点配置合并进 `/etc/ai-chat-m1/Caddyfile`，已有多站点配置时不得用本目录的单站点模板直接覆盖。unit 为 `root:root`、`0644`；配置目录为 `root:caddy`、`0750`，Caddyfile 为 `root:caddy`、`0640`，使 `caddy` 能遍历目录并读取配置；两个环境文件仍为 `root:root`、`0600`，不会被 `caddy` 或 `ragapp` 读取。
3. 校验 unit 和 Caddyfile，执行 `systemctl daemon-reload`；先启动 PostgreSQL、AI、网关。仅有 systemd 的 `active` 状态不代表业务已准备好，继续执行下述健康检查。
4. 短暂切换窗口中停止旧 Caddy 容器，最终复制证书数据，再启动 `ai-chat-caddy`；不要同时抢占 80/443。
5. 完成 HTTPS、注册、登录、上传、向量检索、流式回答、会话保存/删除及重启后持久性验收。仅清理专用测试账号的数据，不删除其他业务数据。
6. 全部验收通过后再停旧项目容器、卸载 Docker；保留受限访问的部署/证书备份和回退记录。不要执行 `docker compose down -v` 或删除 `/var/lib/docker` 来代替迁移验收。

若后续原生服务启动失败，应先查看 journal 日志并使用受控备份恢复对应程序、配置或数据。Docker 已卸载，不能直接通过启动旧容器回退；恢复旧容器运行环境需要单独评估和授权。旧容器配置中的 RDS 已释放，即使恢复旧站点入口也不会恢复旧注册、问答或旧数据。

## 自检

以下命令在 ECS 上由部署者执行，本目录不会自动执行：

```bash
systemd-analyze verify /etc/systemd/system/ai-chat-ai.service /etc/systemd/system/ai-chat-gateway.service /etc/systemd/system/ai-chat-caddy.service
sudo -u caddy env XDG_DATA_HOME=/var/lib/caddy XDG_CONFIG_HOME=/var/lib/caddy/config /usr/local/bin/caddy validate --config /etc/ai-chat-m1/Caddyfile --adapter caddyfile
systemctl status postgresql-18 ai-chat-ai ai-chat-gateway ai-chat-caddy --no-pager
journalctl -u ai-chat-ai -u ai-chat-gateway -u ai-chat-caddy -n 150 --no-pager
ss -lntp
curl --fail --silent --show-error http://127.0.0.1:8000/api/health
curl --fail --silent --show-error https://assistant.ai.ldjava.com/
curl --fail --silent --show-error https://pulse.ldjava.com/
```

需要复核某次流式验收后的异常计数时，可手动使用只读摘要脚本；将起点替换为该次验收前的 Unix 秒数，PID 替换为实际网关进程。脚本截止时间为执行时刻，不适合当作全历史日志检查，也不会创建定时任务：

```bash
python3 deploy/native/check-gateway-logs.py --since-epoch 1792586236 --pid 442803
```

上述相对路径以已上传对应脚本的项目目录为前提。进程重启后须重新获取 PID；不能继续用旧 PID 的零计数推断新进程正常。摘要中的命中数是匹配日志消息的数量，不是独立故障或请求数量。

验证 5432、8000、18081 及 PulseOps 的 18080 仅监听 `127.0.0.1`，Nacos/Redis 的原监听与进程保持不变；检查外网只能访问预期的公网服务。AI 健康接口仅在本机直连验证；当前 Java 网关没有代理 `/api/health`，不能把域名下这个路径的响应当作 AI 健康检查。

确认 `/api` 请求不会落入 SPA 的 `index.html`；对未登录用户的受保护 API 应返回鉴权拒绝而不是 HTML。使用新建专用账号走完整流程，回答应包含测试文档中独有的信息和来源引用，不能只以 HTTP 200 判定检索成功。模型实测会消耗千问对话和向量化额度。

若 SELinux 启用，检查服务、二进制和静态资源标签及审计日志，不要通过关闭 SELinux 或把内部端口开放到公网解决权限问题。

参考：[阿里云 PG18 安装](https://help.aliyun.com/zh/ecs/user-guide/build-a-primary-or-secondary-postgresql-architecture)、[pgvector 官方安装](https://github.com/pgvector/pgvector#yum)、[阿里云 Python 3.11 venv](https://help.aliyun.com/zh/alinux/support/install-a-newer-python-3-on-alibaba-cloud-linux-3)、[Caddy 服务与证书存储](https://caddyserver.com/docs/running)、[Caddy 请求体限制](https://caddyserver.com/docs/caddyfile/directives/request_body)。
