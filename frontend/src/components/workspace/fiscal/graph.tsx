"use client";

import { ArrowRight, Search } from "lucide-react";
import { useEffect, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

import { type Catalog, type Edge, type Entity, type SearchResponse, errorText, fiscalRequest, releaseLabel } from "./api";
import { Qualifiers } from "./evidence";

export function Graph({ token, openEvidence }: { token: string; openEvidence: (id: string, release: string, edge: Edge) => void }) {
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [version, setVersion] = useState("");
  const [query, setQuery] = useState("1942年食盐专卖谁主管");
  const [entityQuery, setEntityQuery] = useState("");
  const [result, setResult] = useState<SearchResponse | null>(null);
  const [selected, setSelected] = useState<{ node: Entity } | { edge: Edge } | null>(null);
  const [busy, setBusy] = useState(false);
  const [loadingCatalog, setLoadingCatalog] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    fiscalRequest<Catalog>(token, `browse${version ? `?release_id=${version}` : ""}`)
      .then(value => { if (active) setCatalog(value); })
      .catch(err => { if (active) setError(errorText(err)); })
      .finally(() => { if (active) setLoadingCatalog(false); });
    return () => { active = false; };
  }, [token, version]);

  const typeLabel = (id: string) => catalog?.concepts.find(item => item.id === id)?.label ?? id;
  async function search(value: string, entity?: Entity) {
    if (!catalog?.release_id || !value.trim()) return;
    setBusy(true);
    setError("");
    setResult(null);
    setSelected(entity ? { node: entity } : null);
    try {
      setResult(await fiscalRequest<SearchResponse>(token, "search", {
        query: value.trim(), release_id: catalog.release_id, entity_id: entity?.entity_id, max_hops: 2, limit: 5,
      }));
    } catch (err) { setError(errorText(err)); }
    finally { setBusy(false); }
  }

  const entities = catalog?.entities.filter(item => `${item.label} ${typeLabel(item.type_id)}`.includes(entityQuery.trim())) ?? [];
  return <>
    <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
      <div><h2 className="font-serif text-2xl font-semibold">知识图谱浏览</h2>
        <p className="text-muted-foreground mt-1 text-sm">选择发布版本，沿有向关系查看逐跳史料。</p></div>
      <label className="space-y-1 text-sm font-medium">发布版本
        <select aria-label="发布版本" className="bg-background ml-3 min-w-40 rounded-md border p-2" value={version === "" ? (catalog?.release_id ?? "") : version} disabled={busy || loadingCatalog} onChange={event => {
          setVersion(event.target.value); setLoadingCatalog(true); setResult(null); setSelected(null); setError("");
        }}>
          {!catalog?.releases.length && <option value="">暂无版本</option>}
          {catalog?.releases.map(release => <option key={release.id} value={release.id}>{releaseLabel(release)}</option>)}
        </select>
      </label>
    </div>
    <div className="grid items-start gap-5 xl:grid-cols-[220px_minmax(0,1fr)_265px]">
      <section className="rounded-lg border bg-card p-4">
        <h3 className="mb-3 font-semibold">实体目录</h3>
        <Input aria-label="筛选实体" placeholder="按名称或类型筛选" value={entityQuery} onChange={event => setEntityQuery(event.target.value)} />
        <div className="mt-3 max-h-[510px] overflow-auto">
          {entities.map(item => <button type="button" key={item.entity_id} disabled={busy || loadingCatalog}
            className="hover:bg-accent focus-visible:ring-ring block w-full rounded-md px-2 py-2 text-left focus-visible:ring-2"
            onClick={() => { setQuery(item.label); void search(item.label, item); }}>
            <span className="block text-sm font-medium">{item.label}</span><span className="text-muted-foreground text-xs">{typeLabel(item.type_id)}</span>
          </button>)}
          {!entities.length && <p className="text-muted-foreground py-3 text-sm">{loadingCatalog ? "正在读取实体…" : "当前没有匹配实体。"}</p>}
        </div>
      </section>
      <section className="min-w-0">
        <form className="mb-3 flex gap-2" onSubmit={event => { event.preventDefault(); void search(query); }}>
          <Input aria-label="图谱查询" value={query} maxLength={300} onChange={event => setQuery(event.target.value)} />
          <Button type="submit" disabled={busy || loadingCatalog || !query.trim()}><Search size={16} />{busy ? "查询中" : "查询两跳"}</Button>
        </form>
        <div className="mb-4 flex flex-wrap gap-2">
          {["1942年食盐专卖谁主管", "江西公卖店怎么开", "1943年食盐战时附加税覆盖期"].map(question =>
            <Button key={question} variant="outline" size="sm" disabled={busy || loadingCatalog} onClick={() => { setQuery(question); void search(question); }}>{question}</Button>,
          )}
        </div>
        {error && <p role="alert" className="text-destructive mb-3 text-sm">{error}</p>}
        <div className="rounded-lg border bg-card p-4">
          <h3 className="mb-3 font-semibold">关系路径</h3>
          {result?.paths.map(path => <div key={path.edges.map(edge => edge.fact_id).join("/")} className="flex flex-wrap items-center gap-2 border-b py-4 last:border-b-0">
            {path.nodes.map((node, index) => <div className="contents" key={node.entity_id}>
              {index > 0 && <button type="button" className="text-primary hover:bg-accent inline-flex items-center gap-1 rounded px-2 py-2 text-sm underline-offset-4 hover:underline"
                aria-label={`关系：${path.edges[index - 1]!.label}`} onClick={() => setSelected({ edge: path.edges[index - 1]! })}>
                {path.edges[index - 1]!.label}<ArrowRight size={16} />
              </button>}
              <button type="button" onClick={() => setSelected({ node })} className="hover:bg-accent rounded-md border bg-background px-3 py-2 text-left text-sm font-medium">
                {node.label}<span className="text-muted-foreground block text-xs font-normal">{typeLabel(node.type_id)}</span>
              </button>
            </div>)}
          </div>)}
          {!result?.paths.length && <p className="text-muted-foreground py-5 text-sm">{result ? "当前版本没有可支持该问题的已发布关系。" : "从实体目录选择一项，或运行上方演示问题。"}</p>}
        </div>
        {result && <div className="text-muted-foreground mt-3 space-y-1 text-sm" aria-live="polite">
          {result.warnings.map(warning => <p key={warning}>{warning}</p>)}
          {result.text_hits.length > 0 && <details><summary>正文线索（{result.text_hits.length} 条）</summary>
            {result.text_hits.map((hit,index) => <p className="mt-2" key={index}>{hit.filename} · {hit.excerpt}</p>)}</details>}
        </div>}
      </section>
      <aside className="rounded-lg border bg-card p-4">
        <h3 className="mb-3 font-semibold">{selected && "node" in selected ? "实体详情" : "关系详情"}</h3>
        {!selected && <p className="text-muted-foreground text-sm">点击路径中的实体或关系查看详情。</p>}
        {selected && "node" in selected && <div className="space-y-3">
          <h4 className="font-serif text-lg font-semibold">{selected.node.label}</h4>
          <Badge variant="outline">{typeLabel(selected.node.type_id)}</Badge>
          {(selected.node.identity_period != null || selected.node.identity_region != null) && <Qualifiers values={{
            ...(selected.node.identity_period ? { time: selected.node.identity_period } : {}),
            ...(selected.node.identity_region ? { region: selected.node.identity_region } : {}),
          }} />}
          <Button size="sm" variant="outline" disabled={busy} onClick={() => {
            setQuery(selected.node.label); void search(selected.node.label, selected.node);
          }}>查询该实体的两跳关系</Button>
        </div>}
        {selected && "edge" in selected && result && <div className="space-y-4">
          <h4 className="font-serif text-lg font-semibold">{selected.edge.label}</h4>
          <Qualifiers values={{ assertion_kind: selected.edge.assertion_kind, ...selected.edge.qualifiers }} />
          <div className="space-y-2">{selected.edge.evidence_ids.map((id,index) =>
            <Button key={id} size="sm" variant="outline" onClick={() => openEvidence(id, result.release_id, selected.edge)}>查看原文证据 {index + 1}</Button>,
          )}</div>
        </div>}
      </aside>
    </div>
  </>;
}
