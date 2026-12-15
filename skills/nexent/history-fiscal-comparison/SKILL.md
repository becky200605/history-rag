---
name: history-fiscal-comparison
description: 比较跨期或跨书的财政指标，检查单位、币制和统计口径，以可复算的证据核验表格总数。
allowed-tools:
  - search_history_evidence
  - get_history_asset
  - search_history_graph
  - calculate_fiscal_comparison
  - verify_fiscal_table
---

# 财政比较

1. 确定基期、对比期和指标。检索相关史料。当返回材料提供资产 ID 且 `get_history_asset` 可用时，读取标准表及单元格定位。
2. 为每个操作数记录原值、时期、期间类型、指标、单位、币制、统计口径、覆盖范围，以及原文 URL、证据 ID、行名和列名。空白、缺字和无法辨识的值传 `null`。原文页中标明的“单位元、表载以千计”等信息也要保留。相同口径采用相同字段写法，差异不可假装一致。
3. 使用 `calculate_fiscal_comparison` 计算差额、比值或增长率。核对同一时期的表载合计时调用 `verify_fiscal_table`。只有表头、注释或其他史料能证明分项互斥时，才将 `components_are_disjoint` 设为真。容差默认零，只有原表有明确舍入依据时才使用非零值并注明依据。
4. 输出对照表、原始读数、单位、工具返回的公式和结果，标明各自来源。工具返回 `blocked` 时列出具体差异。缺少来源或换算依据时，分别呈现读数并说明缺项。报告合计差异时保留原载值和重算值供复核。
