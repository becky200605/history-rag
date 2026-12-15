"use client";

import { ExternalLink } from "lucide-react";
import { useMemo } from "react";

import { Badge } from "@/components/ui/badge";
import { KnowledgePdfReader } from "@/components/workspace/artifacts/knowledge-pdf-reader";
import type { KnowledgeStructuredPage } from "@/core/knowledge/api";

import type { Edge, Evidence } from "./api";

const labels: Record<string, string> = {
  assertion_kind: "事实性质", time: "时间", time_basis: "时间依据", region: "地域", unit: "单位",
  value: "数值", coverage: "实际覆盖", coverage_months: "覆盖月数",
  comparison_limit: "比较限制", sequence: "条文顺序",
  historical_account: "史著记载", legal_rule: "法规规定", statistical_observation: "统计观察",
  reported_event: "史著记载的变动", promulgation: "法规公布", reported_coverage: "原表覆盖期", rule_context: "规则语境",
};

export function Qualifiers({ values }: { values: Edge["qualifiers"] }) {
  return <dl className="grid gap-x-5 gap-y-2 text-sm sm:grid-cols-2">
    {Object.entries(values).map(([key, value]) => <div key={key}>
      <dt className="text-muted-foreground text-xs">{labels[key] ?? key}</dt>
      <dd className="break-words">{labels[String(value)] ?? value}</dd>
    </div>)}
  </dl>;
}

export function EvidenceView({ evidence, edge }: { evidence: Evidence; edge?: Edge }) {
  const canHighlight = Boolean(evidence.bbox && evidence.page_meta?.page_width && evidence.page_meta?.page_height);
  const page = useMemo(() => ({
    data: {
      filename: evidence.filename,
      title: evidence.source_title,
      pdf_page_no: evidence.pdf_page_no,
      page_no: evidence.pdf_page_no,
      page_meta: evidence.page_meta?.page_width ? evidence.page_meta : { page_width: 650, page_height: 964 },
      paragraphs: evidence.paragraph_no ? [{
        paragraph_id: evidence.paragraph_id,
        paragraph_no: evidence.paragraph_no,
        text: evidence.excerpt,
        bbox: canHighlight ? evidence.bbox : undefined,
      }] : [],
    } satisfies KnowledgeStructuredPage,
    imageUrl: evidence.page_image_url,
  }), [evidence, canHighlight]);
  return <section aria-label="证据详情">
    <div className="mb-5 flex flex-wrap items-start justify-between gap-3 border-b pb-4">
      <div><h2 className="font-serif text-xl font-semibold">{evidence.source_title}</h2>
        <p className="text-muted-foreground mt-1 text-sm">PDF 第 {evidence.pdf_page_no} 页{evidence.printed_page && ` · 原书第 ${evidence.printed_page} 页`}{evidence.paragraph_no && ` · 第 ${evidence.paragraph_no} 段`}</p>
      </div>
      <a href={evidence.pdf_url} target="_blank" rel="noreferrer" className="text-primary inline-flex items-center gap-2 text-sm underline-offset-4 hover:underline">打开原 PDF <ExternalLink size={15} /></a>
    </div>
    <div className="grid gap-6 xl:grid-cols-[1.1fr_1fr]">
      <div>
        <div className="mb-2 flex items-center justify-between text-sm font-medium">
          <span>原文页图</span><Badge variant="outline">{canHighlight ? "段落定位" : "页面定位"}</Badge>
        </div>
        {canHighlight && <p className="text-muted-foreground mb-2 text-xs">坐标框来自 OCR，跨栏条文请结合原页与校勘文本核对。</p>}
        <div className="h-[590px] overflow-hidden rounded-lg border bg-background">
          <KnowledgePdfReader
            key={evidence.evidence_id}
            documentUrl={evidence.pdf_url}
            originFilename={evidence.filename}
            originTitle={evidence.source_title}
            initialPdfPageNo={evidence.pdf_page_no}
            focusedPdfPageNo={evidence.pdf_page_no}
            focusedParagraphNo={canHighlight ? evidence.paragraph_no : undefined}
            evidencePage={page}
          />
        </div>
      </div>
      <div className="space-y-5">
        {edge && <section className="rounded-lg border bg-card p-4">
          <h3 className="mb-3 font-semibold">{edge.label}</h3>
          <Qualifiers values={{ assertion_kind: edge.assertion_kind, ...edge.qualifiers }} />
        </section>}
        <section className="rounded-lg border bg-card p-4"><h3 className="mb-2 font-semibold">校勘文本</h3>
          <p className="whitespace-pre-wrap text-sm leading-7">{evidence.reviewed_text ?? "此证据尚无校勘文本，请以原页为准。"}</p>
        </section>
        <section className="rounded-lg border bg-card p-4"><h3 className="mb-2 font-semibold">原始 OCR</h3>
          <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-all text-sm leading-6">{evidence.excerpt}</pre>
        </section>
      </div>
    </div>
  </section>;
}
