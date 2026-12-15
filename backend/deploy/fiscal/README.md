# B 模块部署与 Nexent 接入

B 模块可以用现有 Nexent 所在电脑上的 Python 独立启动。日常联调只需 Python 3.12+、uv、已审核 SQLite 和专用只读凭据。独立服务使用已发布图谱和证据锚点，`text_status=not_run` 是正常输出。联合正文检索需要原 history-rag Gateway 及其知识库配置。本页的独立服务不需要 Qdrant、Embedding、LLM 或 Node。

## 由队友执行

使用团队仓库的 `feature/fiscal-nexent-handoff`。若负责人提供 Git bundle，先在已有的团队仓库执行 `git fetch <bundle 路径> refs/heads/feature/fiscal-nexent-handoff:refs/heads/feature/fiscal-nexent-handoff`，再执行 `git switch feature/fiscal-nexent-handoff`。

在仓库根目录打开 PowerShell 7。保存负责人交接的 `reviewed.sqlite` 到团队授权的本地目录。使用团队分配或双方约定的独立高强度随机只读凭据。

~~~powershell
$env:FISCAL_READ_TOKEN = Read-Host 'B read token' -MaskInput
.\backend\deploy\fiscal\Start-Fiscal.ps1 -SeedPath 'D:/team-private/reviewed.sqlite'
~~~

首次启动校验并复制数据库到 `backend/.fiscal-local/reviewed.sqlite`。已有数据库会保留，日常重启可省略 `-SeedPath`。切换数据使用新的 `FISCAL_DB_PATH`。可传 `-Python` 指定已安装的解释器、`-Port` 改端口，或用 [环境变量模板](env.example.ps1) 设置路径。uv 下载缓存默认也在 `backend/.fiscal-local`。启动脚本不下载 Python。只读端口保持在团队信任边界内。

Linux 或 macOS 从仓库根目录打开 shell，提前把只读凭据注入该会话。

~~~bash
cd backend
export FISCAL_DB_PATH="$PWD/.fiscal-local/reviewed.sqlite"
export UV_CACHE_DIR="$PWD/.fiscal-local/uv-cache"
export UV_PYTHON_DOWNLOADS=never
uv run --no-project --python '>=3.12' python deploy/fiscal/init_db.py /path/to/team-private/reviewed.sqlite "$FISCAL_DB_PATH"
uv run --no-project --python '>=3.12' --with-requirements deploy/fiscal/requirements.txt uvicorn src.community.fiscal_knowledge.service:app --host 127.0.0.1 --port 8001
~~~

默认服务是 `http://127.0.0.1:8001`，`GET /health` 应返回 200。另开 PowerShell，在同一仓库根目录设置相同的读凭据后执行验收。

~~~powershell
$env:FISCAL_READ_TOKEN = Read-Host 'B read token' -MaskInput
$env:UV_CACHE_DIR = Join-Path (Get-Location) 'backend/.fiscal-local/uv-cache'
uv run --no-project --python '>=3.12' python backend/deploy/fiscal/verify_api.py --versions backend/deploy/fiscal/reviewed-releases.json
~~~

## 让 Nexent 的 MCP 服务访问 B

| 实际拓扑 | Nexent 填写的服务根地址 |
| --- | --- |
| MCP 进程和 B 都在同一宿主机直接运行 | `http://127.0.0.1:8001` |
| Nexent 在 Docker Desktop，B 在同机宿主 | `http://host.docker.internal:8001` |
| Nexent 在原生 Linux Docker，B 在同机宿主 | 先为实际发起请求的 Nexent 服务配置 Compose `extra_hosts: ["host.docker.internal:host-gateway"]`，再用上面的地址 |
| B 与 Nexent 分居两台主机 | 从实际 MCP 进程可达的队内私网地址，跨机器优先使用受控 HTTPS |

在容器场景，容器内的 `127.0.0.1` 指向容器自身。若 B 只监听宿主回环而容器连不上，用 `-ListenAddress <可达的宿主接口地址>` 重启，必要时才使用 `-ListenAddress 0.0.0.0`，并限制防火墙只允许受信 Docker 或队内来源。Linux 用 Uvicorn 的 `--host` 调整。无需关闭防火墙。先从实际 MCP 容器访问 `http://host.docker.internal:8001/health`，可使用容器已有的 curl；宿主浏览器成功只能证明宿主链路。

在 Nexent 的 MCP 配置选择 API-to-MCP，服务名称用 `fiscal-history`，粘贴 [OpenAPI 白名单](openapi.json)，填上对应服务根地址。API 路径已经包含 `/api/b/v1`。在认证或 Headers 区配置 `Authorization: Bearer <团队只读凭据>`。如果界面支持，用其连通测试验证，再将转换后的两个工具添加到“战时食盐专卖与征管”测试智能体。Nexent 可能为工具名加服务前缀，核对来源及实际接口。仅把这两个工具加入智能体。 [Nexent 官方接入](https://modelengine-group.github.io/nexent/en/integration/integration-in/mcp.html) · [Docker 宿主网络](https://docs.docker.com/desktop/features/networking/networking-how-tos/)

| 工具 | 请求 | 预期结果 |
| --- | --- | --- |
| `b_search_evidence` | `POST /api/b/v1/search`，JSON `{"query":"1942年食盐专卖谁主管","max_hops":2,"limit":5}`。可带发布版完整 `release_id` | 返回有向路径。第一跳 1942-01 改行，第二跳 1942-10-05 的公布细则主管职责 |
| `b_get_evidence` | `GET /api/b/v1/evidence/<本跳 evidence_id>?release_id=<搜索返回的 release_id>` | 每跳独立返回书名、页段、原文定位和证据。核心案例分别为《民国财政史》PDF 111 页和江西汇编 PDF 12 页 |

原文链接在队友浏览器中打开并实测 PDF 页码和定位。需要鉴权的史料使用团队批准的访问路径。智能体引用时给每一跳独立来源，并区分史著记载的制度时间与法规公布时间。

团队已有的 Streamable HTTP MCP 可通过完整 Gateway 继续使用 `search_history_graph`。在运行该 MCP 的 Gateway 配置 `HISTORY_GRAPH_BASE_URL` 指向可达的完整 B Gateway 根地址，并将 `HISTORY_GRAPH_TOKEN` 配为目标服务的只读令牌。兼容入口复用同一发布库并返回已审核事实。双工具 OpenAPI 仍使用本页白名单。

## 联调验收与排错

| 场景 | 测试 | 通过条件 |
| --- | --- | --- |
| 可达且安全 | 从 MCP 发起健康检查和工具调用 | 健康 200。缺读凭据 401，错误凭据 403，工具白名单只有两个 |
| 跨文献两跳 | “1942 年食盐专卖谁主管” | 国民政府 → 战时食盐专卖 → 财政部盐务总局；两个事实 ID、两个时间限定 |
| 事实回查 | 分别调用两跳的证据接口 | 同一发布版、两份来源、PDF 111 / 12；在浏览器点击实际链接 |
| 本体扩展与旧版复现 | 用 [版本清单](reviewed-releases.json) 对照查询“江西公卖店怎么开” | 0.2 和 0.3-ontology 无许可事实；0.3 有承办资格和保证金、审查登记、取证三项前置条件，旧版的两跳仍可回读 |
| 证据不足反例 | “某家公卖店已经获准营业吗” | `no_evidence`，说明当前材料未证明具体店铺已获准；不能据此断言店铺未获准 |
| 统计口径 | “1943 年食盐战时附加税覆盖几个月” | 1943 年 10—12 月，3 个月，1,202 百万元；不可作全年同口径比较 |

连接拒绝先查监听地址、端口和防火墙；超时查实际 MCP 进程的网络。健康检查 503 查 SQLite 路径、读凭据、是否有已发布版。路径 404 查服务根地址有没有重复拼接 `/api/b/v1`、发布号或证据 ID。工具返回 `text_status=not_run` 时继续按图谱的逐跳证据查原文。若 PDF 链接不可访问，记录来源与 HTTP 状态并找资料负责人确认访问范围。

## 真实模型验证

仅在同时获准使用模型 API 和向该供应商发送指定史料选段时执行。需要负责人另外提供 `salt_corpus.json`、`source_collations.json`，放在 `FISCAL_SOURCE_DIR` 指定目录；两份文件的用途是原始 OCR、校勘与证据锚点。API 日常联调只需已审核 SQLite，无需这两份文件。

在 `backend` 用 `uv sync --locked --no-install-project` 安装完整项目依赖。随仓库的 `uv.lock` 使用原配置中的清华 PyPI 镜像，需要该机器能访问镜像。参照 [模型模板](model.example.yaml) 和 [环境变量模板](env.example.ps1) 设置 `DEER_FLOW_CONFIG_PATH`、`FISCAL_MODEL_ID`、`FISCAL_MODEL_BASE_URL`、`FISCAL_MODEL_API_KEY`。用新建验证库，准备本地审计目录。下面命令可在 PowerShell 或 Bash 逐条执行。

~~~text
uv run --no-sync python -m src.community.fiscal_knowledge --db .fiscal-local/model.sqlite --kind ontology --stage initial --model fiscal-review-model --audit-file .fiscal-local/audit/01-ontology.json
uv run --no-sync python -m src.community.fiscal_knowledge --db .fiscal-local/model.sqlite --kind facts --stage baseline --model fiscal-review-model --audit-file .fiscal-local/audit/02-facts.json
uv run --no-sync python -m src.community.fiscal_knowledge --db .fiscal-local/model.sqlite --kind facts --stage cross_document --model fiscal-review-model --audit-file .fiscal-local/audit/03-cross-document.json
uv run --no-sync python -m src.community.fiscal_knowledge --db .fiscal-local/model.sqlite --kind extension --stage extension --model fiscal-review-model --audit-file .fiscal-local/audit/04-extension.json
uv run --no-sync python -m src.community.fiscal_knowledge --db .fiscal-local/model.sqlite --kind facts --stage extension --model fiscal-review-model --audit-file .fiscal-local/audit/05-extension-facts.json
~~~

阶段之间由 B 审核人审阅并发布，至少先发布本体、再抽取事实，先批准并发布扩展、再抽取扩展事实。审核阶段用原 Gateway（`uv run --no-sync uvicorn src.gateway.app:app --host 127.0.0.1 --port 8002 --lifespan off`），配置 `FISCAL_DB_PATH` 指向验证库，设置分离的 `FISCAL_REVIEW_TOKEN`、`FISCAL_REVIEWER_ID`，用原审核页面或 `/docs` 中的审核接口。原始输出和日志只留在获准位置。真实调用尚未验证；`--replay` 只用于离线回归。

## 分工与交接边界

- **B 负责人**负责安排 GitHub 分支写入权限、确认史料选段及已审核数据库可在团队内传阅、交接数据与哈希、审核模型候选。不要把含史料的 SQLite、OCR、校勘、原书扫描、模型审计或凭据上传到公开仓库。可用 PowerShell `Get-FileHash -Algorithm SHA256 <文件路径>` 核验交接文件。
- **队友**负责在已部署 Nexent 的电脑上启动 B、限制网络监听、填入 Nexent 认证、导入两项工具并验证模型与引用呈现。模型和史料传输权限由团队负责人确认，联调记录可以分享状态和版本号。
