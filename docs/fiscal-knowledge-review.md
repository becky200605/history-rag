# 战时食盐专卖与征管｜审核记录及本地联调

2026-12-14。以下批次按用户审核意见和原图复核发布到本地 SQLite 审阅库。候选由真实史料人工整理，测试使用样例复放。真实模型归纳本体、抽取事实、提出扩展均待最终实测。

## 候选修订与原文核对

| 项目 | 核对与处理 |
| --- | --- |
| 组织主体 | 上位类别为组织主体，下设政权、行政机关。改行和恢复由政权发出，主管机关和辖管机关的值域为行政机关。术语“国民党政府”只有在杨书指定证据段中映射到“国民政府”。“盐务稽核总所”与“财政部盐务总局”分别保留。 [本体与术语](../backend/src/community/fiscal_knowledge/data/ontology_initial.json) |
| 两种时间语义 | 杨书 PDF 111 底部起句、PDF 112 顶部续文支持 1942-01 改行专卖及 1945-02 恢复征税，字段为史著记载的制度时间。江西汇编 PDF 12 原图的施行细则标题确认 1942-10-05 公布，第二条确认财政部盐务总局及所辖机关。主管关系锚定在细则公布时点。 |
| 表 3-5 | PDF 112 原图 1943 年行的战时附加税收入为 1,202 百万元。脚注 1 说明同年 10 月开始，只含三个月。资料保留 10—12 月、3 个月和全年比较限制。专卖收入、盐税收入、战时附加税收入分别建术语。 |
| 江西许可 | PDF 36 第三条支持正当殷实商人或依法组织的合作社承办。第四条支持按第十四条规定缴保证金 → 审查合格准予登记 → 领取销盐许可证后方可营业。资格与三项前置条件分别有独立事实。第四条许可证之后并列的文书名称字形仍待复核，当前许可事实仅采用可辨认的许可证要求。保证金具体金额未纳入。 |

原始 OCR 保留在 `salt_corpus.json`。改行、统计、机关及许可的选段校勘文本与所复核页图的 SHA-256 另存。证据接口返回 `excerpt` 原始 OCR 与 `reviewed_text` 校勘文本。源页图用 PDF 页序定位。 [原始 OCR](../backend/src/community/fiscal_knowledge/data/salt_corpus.json) · [校勘数据](../backend/src/community/fiscal_knowledge/data/source_collations.json)

## 本地发布前后对比

| 批次 | 本地发布 ID 前 12 位 | 已发布事实 | 结果 |
| --- | --- | ---: | --- |
| 0.1-ontology | `811ce2f99ddf` | 0 | 初始本体和术语通过 |
| 0.1 | `81c2fcde0b42` | 3 | 改行、恢复、表 3-5 观察可查询 |
| 0.2 | `1e6eccbcfe38` | 5 | 国民政府 → 战时食盐专卖 → 财政部盐务总局，两跳各有事实 ID、各自日期与来源 |
| 0.3-ontology | `7afa2e662a2f` | 5 | 许可概念和关系已发布，江西条件查询仍无已发布事实 |
| 0.3 | `a7a9bb957c35` | 10 | 江西公卖店规则、承办资格和三项前置条件可查询，旧版可回读 |

审阅库和完整版本清单位于项目目录的 `.validation/fiscal-review/pending.sqlite` 与 `.validation/fiscal-review/reviewed-releases.json`。SQLite 候选记录包含审核状态、理由、审核执行者、来源、基线版本和发布版。原待审本体作为被替代记录保留。

## 只读工具调用样例

B 路由在 Gateway 设置 `FISCAL_DB_PATH` 时挂载。工具鉴权使用单独配置的 `FISCAL_READ_TOKEN`。审核路由使用 `FISCAL_REVIEW_TOKEN` 和 `FISCAL_REVIEWER_ID`。本地启动或集成时，给 MCP 客户端配置 B 的读凭据和可访问的服务根地址。

~~~powershell
$root = 'http://127.0.0.1:8001'
$headers = @{Authorization = "Bearer $env:FISCAL_READ_TOKEN"}
$spec = Invoke-RestMethod "$root/api/b/v1/openapi.json" -Headers $headers
$body = @{query='1942年食盐专卖谁主管'; max_hops=2; limit=5} | ConvertTo-Json -Compress
$result = Invoke-RestMethod "$root/api/b/v1/search" -Method Post -Headers $headers -ContentType 'application/json; charset=utf-8' -Body $body
foreach ($edge in $result.paths[0].edges) {
  $id = $edge.evidence_ids[0]
  Invoke-RestMethod "$root/api/b/v1/evidence/${id}?release_id=$($result.release_id)" -Headers $headers
}
~~~

白名单只导出 `b_search_evidence` 和 `b_get_evidence`。前者返回有向路径、逐跳证据 ID、正文线索和状态。后者返回同一发布版的 OCR、校勘、页段、PDF 和原图网址。PDF 阅读链接使用页码片段，精确段落可调用 `locator_url`。正文空结果时保留图谱证据。正文服务异常返回 `partial`。询问具体店铺是否获准时返回 `no_evidence` 与限制说明。

查询 `江西公卖店怎么开` 时，在请求体显式带 0.2 的完整 `release_id` 会返回 `no_evidence`，省略版本号会读当前 0.3。图谱与事实证据按发布版本回读。正文线索来自调用时的既有索引。取证请求沿用查询返回的 `release_id`。

## 生成与审核入口

在工作树的 `backend` 目录运行 `python -m src.community.fiscal_knowledge --db <本地库路径> --kind ontology --stage initial --replay`。真实模型改用 `--model <项目模型名>`，人工修订用 `--input <JSON路径>`。另两个环节分别用 `--kind facts --stage baseline|cross_document|extension` 和 `--kind extension --stage extension`。每批以已发布本体为准。本地审批和历史查看使用 `/api/b/v1/admin/proposals`、`/api/b/v1/admin/releases` 与 `/api/b/v1/admin/releases/{release_id}`。成员 C 的 Nexent 租户与网络验证待联调。
