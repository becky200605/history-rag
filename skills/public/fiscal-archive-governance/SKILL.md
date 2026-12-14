---
name: fiscal-archive-governance
description: 用于财政历史档案的资料接入、编目、原文定位、表格与图片登记、质量核验和版本回查。仅在处理财政史料资产或需要循证引用时使用。
---

# 财政历史档案资产管理

1. 新资料先调用 `ingest_files`，再以 `get_ingestion_status` 检查解析结果。原仓库的解析失败或尚未建索引时，不将文件当成已可检索。目录调整先预览，确认后提交。
2. 编目先调用 `extract_book_metadata` 查看候选和依据，再由人工用 `review_book_metadata` 修订。出版年份与史料覆盖年份分别记录，不把模型候选当成已确认事实。
3. 查证采用 `book_search` → `knowledge_search` → `knowledge_locate`。引用带文献标识、实际扫描件、PDF 页序、印刷页码（若有）与段落位置；保留原文出处。
4. `get_structured_page` 查看段落及区域坐标。`correct_paragraph` 和版本接口保存原识别值、修订值、修改人和依据。翻译不得覆盖原文。
5. 仅对已经由解析器输出或人工核对的单元格用 `parse_table_structure` 登记表格。`get_cell_context` 返回行列标题、单位、注释和来源。数字勾稽必须先确认分项范围、单位和舍入规则；差异交人工核对扫描页。
6. `record_cell_semantics` 区分零、原表空白、破折号、省略号、无法辨认和 OCR 失败。`link_explanatory_note` 记录凡例及适用表格；`save_dual_value` 同时保存原始表达与规范候选。
7. `link_scans_and_pages` 仅在核实版次后登记扫描件互补页。`extract_image_assets` 当前登记已识别的图片区域，`link_image_context` 关联图题、图注和正文。
8. `list_quality_issues` 返回待核验事项，`resolve_quality_issue` 记录修订、保留原值或暂无法核验的依据。向成员 B、C 交付时使用 `query_asset`，旧引用通过 `get_asset_revision` 回放。

## 能力边界

表格单元格和图片区域的自动视觉识别、修订值回写原仓库检索索引、前端高亮尚未完成。未核验的数值不得表述为已确认事实。原仓库服务或其解析依赖不可用时，源资料工具会返回错误。
