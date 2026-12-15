# 成员 A · 多模态数据资产接入与治理

## 启动方式

独立版是 Nexent 本机联调使用的服务。从仓库根目录运行：

```powershell
Set-Location backend/deploy/module1
python -m pip install -r requirements.txt
python -m uvicorn main:app --host 127.0.0.1 --port 8765
```

OpenAPI 在 /openapi.json。Docker Desktop 同机部署的 Nexent 可用
http://host.docker.internal:8765 作为 API 转 MCP 的候选地址，实际以容器连通性为准。
资产与质量查询页在 /asset-console。质量处理、版本修订走对应 API。给问答智能体
绑定查询工具，写入工具由资料管理员按需使用。Skill 位于
skills/public/fiscal-archive-governance/SKILL.md。

嵌入式 Gateway 的 API 前缀为 /api/module1，使用 backend/src/gateway/module1/openapi.json，
从 Gateway 复用已有的文献、解析和检索功能。控制台路径为 /api/module1/asset-console。
生产和本地 Nginx 均配置该前缀。

## 数据连接

独立版将资料及资产版本存放在 data/ 和 module1.sqlite3，可用 MODULE1_DATA_DIR 和
MODULE1_DB 指向另外的目录与数据库。迁移已有演示时，使用原实例的这两个路径。
MODULE1_ARCHIVE_DB 可指定 history-rag 的 paragraphs.db，只读查书目、正文和原文定位。

向量检索读取 QDRANT_URL、QDRANT_API_KEY、QDRANT_COLLECTION_NAME、OPENAI_API_KEY。
archive.example.yaml 提供非机密默认值。需要覆盖模型和地址时，用 MODULE1_HISTORY_CONFIG 指向授权配置。
腾讯云实例需要团队认可的可达地址。向量命中返回索引中的片段与出处，完整页面从文件或原站取得。

## 元数据映射

| 来源 | A 字段 | 用法 |
| --- | --- | --- |
| 导入文献标识、原文件名称 | document_id / doc_id、filename | 书目检索、资产归属与引用 |
| 文献题名、作者、出版者、出版年 | title、author、publisher、publication_year | 原文依据和候选值按编目字段保存 |
| 页、PDF 页序、印刷页 | page_no、pdf_page_no、book_page_no | 分别记录，引用保留原定位 |
| 版面区域、源文摘录 | bbox / position、quote | 保留定位坐标或原文来源 |
| 表格行列标题、原值、规范值 | row_header、column_header、raw、normalized | 支持核对数值及范围 |
| 单位、单位出处、表注 | unit、unit_source、footnote_ids | 单元格上下文与表注回查 |
| 核验状态、修订版本 | verification、version、expected_version | 标记待核验，提交修订时检查当前版本 |

资产 ID 在修订时保留。同一资产的新版本记录操作者、理由、时间与修订内容；
指定 asset_id 和 version 可以回读历史。质量问题记录处理、核验和可用状态。

## 演示与检查

examples/ 提供三类明确标注为虚构的样本。TXT 可验证入库与正文回查，
XLSX 可验证工作表解析及表格登记，PNG 可验证图片入库与待 OCR 状态。
真实史料、模型密钥、运行数据库和录屏按团队授权渠道管理。

独立版纯扫描件登记为待 OCR，翻译依赖原 Gateway 的模型服务。
表格结构可由解析产物或人工确认后登记，OCR 并不自动生成所有表格资产。
从仓库根目录执行：

```powershell
python -m unittest discover -s backend/deploy/module1/tests -q
python -m unittest discover -s backend/tests -p test_module1_embedded.py -q
```
