# 财政历史智能知识库

财政历史智能知识库是基于大语言模型的财政历史智能分析平台，集成了**子代理**、**记忆**和**沙箱**等能力，通过**可扩展技能**驱动，几乎可以完成任何任务。


## 对话响应速度配置

默认在正文与参考文献完成后结束回答，再由页面独立请求建议问题；建议问题失败不会阻塞下一次提问。`config.yaml` 的 `suggestions.mode` 支持 `deferred`（默认）、`inline`（建议问题写入回答文本，兼容旧客户端）和 `disabled`。独立请求使用关闭思考的模型，`suggestions.model_name` 可单独指定，等待上限由 `timeout_seconds` 控制（默认 10 秒）。

任务记忆独立于个人记忆 `memory`：`task_memory.enabled` 控制任务成果读写，`retrieval_enabled` 只控制召回；首轮默认最多等待 450 毫秒，后续召回最多等待 3 秒，超时继续正常检索原始史料。相同查询缓存 60 秒（最多 128 项），当前进程写入任务成果后自动失效。缓存只保存原始结果，每次召回重新映射当前会话的引用编号。

## 知识库浏览与生产发布

知识库支持按目录浏览书籍卡片，在书籍详情中查看摘要、PDF 书签和已识别的章节目录。章节链接只使用能够核对的 PDF 页码；缺少对应关系时保留印刷页码，不猜测跳转位置。

模型密钥通过环境变量提供；本地配置中的 `MINIMAX_API_KEY` 和 `DEEPSEEK_MODEL_API_KEY` 可放入 `backend/.env`。生产环境文件 `backend/.production.env`、`frontend/.production.env` 留在服务器上，不纳入版本控制。发布代码时保留服务器维护的模型列表、环境变量、数据库、知识库文件和 LangGraph 检查点挂载。

## 本机状态目录

本机应用使用 `.history-rag/` 保存运行状态。已有数据目录时，可通过 `HISTORY_RAG_HOME` 指向原目录，或将目录迁到新位置。若使用本地向量库，同时将 `QDRANT_LOCAL_PATH` 指向原索引目录。接入腾讯云时仍使用原 Qdrant 地址与集合。已有生产容器会复用已挂载的状态目录，也可通过 `PROD_STATE_DIR` 显式指定。

## 持续集成

GitHub Actions 在拉取请求、`main` 推送和手动触发时运行。检查包括 Python 后端测试、财政史服务的 Ruff 检查、Next.js 生产构建，以及 Shell 和 Compose 配置校验。全仓 Ruff 问题单独报告。测试和构建使用本地占位配置。

## Nexent 接入

网站入口为 `/workspace/history-research`。Next.js 使用网站登录态调用 Gateway，后者对接 Nexent 北向会话并转发流式回答、工具状态和史料引用。Nexent 智能体、财政史 MCP 配置和 Skill 安装均由本机启动脚本生成，三个 Skill 源文件位于 [skills/nexent](skills/nexent/)。财政史 MCP 提供共享史料检索、财政比较、表格核验，以及按需连接成员 A 的资产和标准表、成员 B 的联合检索和图谱证据。

在已启动 Docker Desktop 的 Mac 上，从仓库根目录运行以下命令。首次启动安装固定版本 Nexent v2.9.3，并把安装副本和工作目录放到已忽略的 `.nexent-local/`。网站在 `http://127.0.0.1:2026/workspace/history-research`，Nexent 在 `http://127.0.0.1:3300`。

```sh
python3 scripts/nexent-local.py up
python3 scripts/nexent-local.py status
python3 scripts/nexent-local.py check-retrieval
```

已有 Nexent 容器时，执行 `python3 scripts/nexent-local.py configure --nexent-env /path/to/nexent/deploy/env/.env`，使用该安装的管理员配置。将原有腾讯云 Qdrant 地址、集合名和所需凭据填入本机 `backend/.env`。Embedding 继续使用集合原有模型。若原地址为 `host.docker.internal:6333`，需要先在 Docker 宿主机恢复原端口转发。配置独立的 `HISTORY_NEXENT_MODEL_NAME`、`HISTORY_NEXENT_MODEL_BASE_URL`、`HISTORY_NEXENT_MODEL_API_KEY` 后，可再次执行 `configure` 发布智能体。变量见 [backend/.env.example](backend/.env.example)。

手动部署时，网站通过 Gateway 的 `/internal/nexent/chat` 发起聊天，Nexent 通过同一 Gateway 的 `/internal/history-mcp` 发现和调用财政史工具。Docker 共用网络下可用 `http://history-rag-gateway:8001/internal/history-mcp`。Gateway 的 `HISTORY_MCP_WEBSITE_ORIGIN` 使用浏览器可访问的网站地址，`HISTORY_NEXENT_BASE_URL` 使用 Nexent 北向网关地址。Gateway 与 Next.js 使用同一个 `HISTORY_NEXENT_PROXY_TOKEN`。

原文 PDF 和解析产物通过 `HISTORY_KNOWLEDGE_DIR` 挂载，目录结构为 `docs/`。MinerU HTTP 解析读取 `MINERU_API_ENABLED` 和 `MINERU_API_TOKEN`。成员 A、B 的服务地址分别通过 `HISTORY_ASSET_BASE_URL` 和 `HISTORY_GRAPH_BASE_URL` 配置，对应读取 `GET /api/assets/{asset_id}` 和 `GET /api/evidence/search?q=...&limit=...`。

## 财政史本体与证据审核

在 `/workspace/fiscal` 浏览发布版图谱、核查原文及审核候选。部署、凭据和证据定位见 [B 模块交付说明](backend/deploy/fiscal/README.md)，半自动知识候选流程见 [候选审阅及本地命令](docs/fiscal-knowledge-review.md)。

API-to-MCP 可导入 B 的两个只读工具。已有 Nexent Streamable HTTP 工具可通过团队 Gateway 的 `GET /api/evidence/search` 读取同一发布库，保留既有的 A 模块资产与共享正文检索。

本地财政史图谱使用已审核的 SQLite。首次配置时在 `backend/.env` 中填写宿主机的 `FISCAL_DB_PATH` 后运行现有启动脚本。脚本会将数据库备份到本地持久化目录，前端默认通过团队 Gateway 读取它。图谱读取和审核分别使用 `FISCAL_READ_TOKEN` 与 `FISCAL_REVIEW_TOKEN`，审核另需 `FISCAL_REVIEWER_ID`。

模块一在 Docker 中将资产和版本保存在 `HISTORY_RAG_HOME/module1`。部署脚本会在替换运行中的旧容器前迁移原默认路径的数据库。写接口使用 `MODULE1_WRITE_TOKEN` 和服务端配置的 `MODULE1_WRITER_ID`，C 模块读取标准表使用单独的 `MODULE1_READ_TOKEN`。表格应为参与计算的单元格记录已核验数值与财政口径。

财政史 MCP 在向量检索失败时使用可用的共享关键词索引，工具返回实际检索方式和说明。本机配置脚本会同步现有 Nexent 智能体的财政史工具绑定，并在已发布绑定发生变化时发布新版本。
