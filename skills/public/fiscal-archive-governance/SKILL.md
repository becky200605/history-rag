---
name: fiscal-archive-governance
description: 处理财政历史档案的接入、编目、文字表格图片资产化、逐项质量核验和版本化交付。适用于需要把分析结论回查到原扫描件及其当时版本的任务。
---

# 财政历史档案数据资产治理

1. 用 `ingest_files` 接入资料，逐份检查 `get_ingestion_status`。同一文件或同版本扫描件须先核对。用 `manage_document` 显式重解析或重建索引。目录调整先 `preview_folder_reorganization`，逐项确认后再以预览版本调用 `commit_folder_reorganization`。
2. 用 `extract_book_metadata` 形成编目草稿，核对原文依据后以 `review_book_metadata` 修改。出版年与史料覆盖时期分开。用 `get_book_outline` 获取可核对页码的目录。
3. 用 `get_structured_page` 读取文本及 PDF 页序、印刷页码和区域坐标。用 `translate_page` 翻译但保留原文。修订用 `correct_paragraph` 保存识别原值、修订值、原文位置、修改人和理由。
4. 从真实解析结果或人工核对结果构造单元格，再用 `parse_table_structure` 登记；它不凭空从扫描图像识别表格。用 `correct_table_structure` 校正行列及脚注，以 `get_cell_context` 查数值、表头、单位与来源。仅在分项范围与单位确定后用 `reconcile_table_total`；不一致时对照扫描件，不自动更改原表。
5. 对零、空白、破折号、省略号、破损与 OCR 失败用 `record_cell_semantics` 区分。凡例解释须有原文依据，用 `link_explanatory_note` 绑定适用表格。用 `save_dual_value` 并列保存原始表达和规范候选，未经确认不得按候选值统计。
6. 确认同一版本时核对书名、出版信息与版次，再用 `link_scans_and_pages` 登记互补页。引用必须指向识别结果实际来自的扫描件及 PDF 页。
7. 用 `extract_image_assets` 登记真实解析的图片区；用 `link_image_context` 关联图题、图注、子图和正文。用 `list_quality_issues` 查看问题，以 `resolve_quality_issue` 保存修订、保留原值或无法确认的结论与依据。
8. 变更资产用 `commit_asset_revision`，引用旧结论用 `get_asset_revision` 读取当时版本。面向史料问题按 `book_search` → `knowledge_search` → `knowledge_locate` 查证。成员 B、C 用 `query_asset` 获取当前资产、版本和核验状态。

`knowledge_search` 在本模块接史料 REST `/api/knowledge/search`；原仓库同名 LangGraph 工具当前用于任务记忆，不能混用。左右对照与区域高亮属于前端。概念归并、历史地名消歧和跨表可比性判断交给成员 B。未核实的内容标记待核验，不生成伪造史料或处理结果。
