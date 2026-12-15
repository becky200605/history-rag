"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

import { type Edge, type Evidence, fiscalRequest, errorText } from "./api";
import { EvidenceView } from "./evidence";
import { Graph } from "./graph";
import { Review } from "./review";

function Credentials({ review, connect }: { review: boolean; connect: (token: string) => void }) {
  const [value, setValue] = useState("");
  const title = review ? "审核凭据" : "图谱读取凭据";
  return <form className="max-w-lg rounded-lg border bg-card p-5" onSubmit={event => {
    event.preventDefault(); if (value.trim()) connect(value.trim());
  }}>
    <label className="mb-2 block font-medium" htmlFor={review ? "fiscal-review-key" : "fiscal-reader-key"}>{title}</label>
    <div className="flex gap-2"><Input id={review ? "fiscal-review-key" : "fiscal-reader-key"} type="password" autoComplete="off" value={value} onChange={event => setValue(event.target.value)} /><Button disabled={!value.trim()}>连接</Button></div>
  </form>;
}

export function FiscalWorkspace() {
  const [tab, setTab] = useState("graph");
  const [reader, setReader] = useState("");
  const [reviewer, setReviewer] = useState("");
  const [evidence, setEvidence] = useState<{ item: Evidence; edge?: Edge } | null>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");

  async function openEvidence(id: string, release: string, edge: Edge) {
    setEvidence(null); setPending(true); setError(""); setTab("evidence");
    try {
      const item = await fiscalRequest<Evidence>(reader, `evidence/${id}?release_id=${release}`);
      setEvidence({ item, edge });
    } catch (err) { setError(errorText(err)); }
    finally { setPending(false); }
  }

  return <main className="h-full overflow-auto">
    <div className="mx-auto max-w-[1540px] px-4 py-6 sm:px-7">
      <header className="mb-5 border-b pb-4">
        <h1 className="text-primary font-serif text-3xl font-bold">战时食盐专卖与征管</h1>
        <p className="text-muted-foreground mt-1 text-sm">1942—1945 年 · 国民政府中央制度与江西区</p>
      </header>
      <Tabs value={tab} onValueChange={setTab}>
        <TabsList aria-label="财政史工作区" className="mb-4">
          <TabsTrigger value="graph">知识图谱</TabsTrigger><TabsTrigger value="review">本体审核</TabsTrigger><TabsTrigger value="evidence">原文证据</TabsTrigger>
        </TabsList>
        <TabsContent value="graph" forceMount className="data-[state=inactive]:hidden">
          {reader ? <><div className="mb-2 flex justify-end"><Button size="sm" variant="ghost" onClick={() => { setReader(""); setEvidence(null); }}>断开读取凭据</Button></div><Graph token={reader} openEvidence={(...args) => void openEvidence(...args)} /></> : <Credentials review={false} connect={setReader} />}
        </TabsContent>
        <TabsContent value="review" forceMount className="data-[state=inactive]:hidden">
          {reviewer ? <><div className="mb-2 flex justify-end"><Button size="sm" variant="ghost" onClick={() => { setReviewer(""); setEvidence(null); }}>断开审核凭据</Button></div><Review token={reviewer} openEvidence={item => { setError(""); setEvidence({ item }); setTab("evidence"); }} /></> : <Credentials review connect={setReviewer} />}
        </TabsContent>
        <TabsContent value="evidence">
          {pending && <p role="status" className="text-muted-foreground">正在取得原文证据…</p>}
          {error && <p role="alert" className="text-destructive">{error}</p>}
          {evidence ? <EvidenceView evidence={evidence.item} edge={evidence.edge} /> : !pending && !error && <p className="text-muted-foreground">在图谱关系或待审核候选中选择一条证据。</p>}
        </TabsContent>
      </Tabs>
    </div>
  </main>;
}
