"use client";

import { useEffect, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

import { type Candidate, type Concept, type Evidence, type Ontology, type Release, errorText, fiscalRequest, releaseLabel } from "./api";
import { Qualifiers } from "./evidence";

type ReleaseView = Release & { ontology: Ontology };
const statusLabel: Record<string,string> = { pending: "待审核", approved: "已批准", rejected: "已拒绝" };
const kindLabel: Record<string,string> = { ontology: "初始本体", extension: "本体扩展", facts: "事实候选", unresolved_fact: "待修订事实" };
function items(ontology: Ontology) {
  return [
    ...ontology.concepts.map(item => ({ kind: "概念", ...item })),
    ...ontology.relations.map(item => ({ kind: "关系", ...item })),
    ...ontology.terms.map(item => ({ kind: "术语", ...item })),
  ];
}

function diff(before: Ontology, after: Ontology) {
  const key = (item: {kind: string; id: string}) => `${item.kind}/${item.id}`;
  const old = new Map(items(before).map(item => [key(item), item]));
  const next = new Map(items(after).map(item => [key(item), item]));
  return [
    ...Array.from(next, ([id,item]) => ({ id, item, state: old.has(id) ? "修改" : "新增" })).filter(({id,item}) => JSON.stringify(old.get(id)) !== JSON.stringify(item)),
    ...Array.from(old, ([id,item]) => ({ id, item, state: "移除" })).filter(({id}) => !next.has(id)),
  ];
}

export function Review({ token, openEvidence }: { token: string; openEvidence: (item: Evidence) => void }) {
  const [versions, setVersions] = useState<Release[]>([]);
  const [current, setCurrent] = useState<ReleaseView | null>(null);
  const [baseline, setBaseline] = useState<ReleaseView | null>(null);
  const [compareId, setCompareId] = useState("");
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [filter, setFilter] = useState<"pending" | "approved" | "rejected" | "all">("pending");
  const [page, setPage] = useState(0);
  const [focus, setFocus] = useState("");
  const [reason, setReason] = useState("");
  const [chosen, setChosen] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [generation, setGeneration] = useState(0);

  useEffect(() => {
    let active = true;
    const candidatesQuery = new URLSearchParams({ limit: "25", offset: String(page * 25) });
    if (filter !== "all") candidatesQuery.set("status", filter);
    Promise.all([
      fiscalRequest<{ items: Release[]; current_release_id: string | null }>(token, "admin/releases"),
      fiscalRequest<{ items: Candidate[] }>(token, `admin/proposals?${candidatesQuery}`),
    ]).then(async ([releaseList, proposals]) => {
      const latest = releaseList.current_release_id
        ? await fiscalRequest<ReleaseView>(token, `admin/releases/${releaseList.current_release_id}`) : null;
      if (active) {
        setVersions(releaseList.items); setCurrent(latest); setCandidates(proposals.items);
      }
    }).catch(err => { if (active) setError(errorText(err)); });
    return () => { active = false; };
  }, [token, generation, filter, page]);

  useEffect(() => {
    if (!compareId) return;
    let active = true;
    fiscalRequest<ReleaseView>(token, `admin/releases/${compareId}`)
      .then(value => { if (active) setBaseline(value); })
      .catch(err => { if (active) setError(errorText(err)); });
    return () => { active = false; };
  }, [token, compareId]);

  const selected = candidates.find(item => item.id === focus);
  const publishedLabel = versions.find(item => item.id === current?.id);
  const changes = current && baseline && baseline.id === compareId ? diff(baseline.ontology, current.ontology) : [];
  const publishable = (item: Candidate) => item.status === "approved" && !item.published_release_id && item.base_release_id === (current?.id ?? null);
  const title = (item: Candidate) =>
    item.body.subject && item.body.object ? `${item.body.subject.label} → ${item.body.object.label}` : kindLabel[item.kind] ?? item.kind;

  async function update(path: string, body: unknown, message: string) {
    setBusy(true); setNotice(""); setError("");
    try {
      await fiscalRequest(token, path, body);
      setNotice(message); setChosen([]); setReason(""); setGeneration(value => value + 1);
    } catch (err) { setError(errorText(err)); }
    finally { setBusy(false); }
  }

  return <>
    <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
      <div><h2 className="font-serif text-2xl font-semibold">本体与知识审核</h2>
        <p className="text-muted-foreground mt-1 text-sm">检查候选来源和版本差异，批准后选中候选发布。</p>
      </div>
      <Badge variant="outline">当前版本 {publishedLabel ? releaseLabel(publishedLabel) : "暂无发布"}</Badge>
    </div>
    {notice && <p role="status" className="mb-3 rounded border bg-card p-3 text-sm">{notice}</p>}
    {error && <p role="alert" className="text-destructive mb-3 text-sm">{error}</p>}
    <div className="grid items-start gap-5 xl:grid-cols-[minmax(310px,1fr)_minmax(0,1.4fr)]">
      <section className="rounded-lg border bg-card p-4">
        <h3 className="mb-3 font-semibold">候选审核</h3>
        <div className="mb-3 flex flex-wrap gap-2">
          {(["pending","approved","rejected","all"] as const).map(value =>
            <Button size="sm" key={value} variant={filter === value ? "default" : "outline"} onClick={() => { setFilter(value); setPage(0); setFocus(""); setChosen([]); setReason(""); }}>
              {statusLabel[value] ?? "全部"}
            </Button>)}
        </div>
        {!candidates.length && <p className="text-muted-foreground py-4 text-sm">当前列表没有候选。</p>}
        {candidates.map(item => <div className="flex items-center gap-2 border-b py-2 last:border-b-0" key={item.id}>
          {publishable(item) && <input type="checkbox" aria-label={`选择发布 ${title(item)}`} checked={chosen.includes(item.id)} onChange={event => {
            setChosen(event.target.checked ? [...chosen, item.id] : chosen.filter(id => id !== item.id));
          }} />}
          <button type="button" className="hover:bg-accent flex-1 rounded px-2 py-1 text-left text-sm" onClick={() => { setFocus(item.id); setReason(""); }}>
            <span className="font-medium">{title(item)}</span><span className="text-muted-foreground ml-2 text-xs">{item.published_release_id ? "已发布" : statusLabel[item.status]}</span>
          </button>
        </div>)}
        {(page > 0 || candidates.length === 25) && <div className="mt-2 flex gap-2">
          <Button size="sm" variant="outline" disabled={page === 0} onClick={() => { setPage(page - 1); setChosen([]); setFocus(""); }}>上一页</Button>
          <Button size="sm" variant="outline" disabled={candidates.length < 25} onClick={() => { setPage(page + 1); setChosen([]); setFocus(""); }}>下一页</Button>
        </div>}
        {(filter === "approved" || filter === "all") && <Button className="mt-3" disabled={!chosen.length || busy}
          onClick={() => void update("admin/releases", { base_release_id: current?.id ?? null, candidate_ids: chosen }, "新版本已发布。")}>发布选中的候选</Button>}
        {selected && <div className="mt-4 space-y-3 rounded border p-3">
          <h4 className="font-semibold">{title(selected)}</h4>
          {selected.body.validation_error && <p className="text-destructive text-sm">{selected.body.validation_error}</p>}
          {selected.body.predicate_id && <p className="text-muted-foreground text-sm">关系类型 {current?.ontology.relations.find(item => item.id === selected.body.predicate_id)?.label ?? selected.body.predicate_id}</p>}
          {selected.body.qualifiers && <Qualifiers values={selected.body.qualifiers} />}
          {[...(selected.body.concepts ?? []), ...(selected.body.relations ?? [])].map((item: Concept) => <p className="text-sm" key={item.id}><b>{item.label}</b> · {item.definition}</p>)}
          {selected.evidence.map(item => <div key={item.evidence_id} className="rounded-md border p-2">
            <Button size="sm" variant="link" className="h-auto whitespace-normal px-0 text-left" onClick={() => openEvidence(item)}>
              {item.source_title} · PDF {item.pdf_page_no} 页
            </Button>
            <p className="text-muted-foreground mt-1 line-clamp-3 text-xs leading-relaxed">{item.reviewed_text ?? item.excerpt}</p>
          </div>)}
          {selected.reason && <p className="text-sm">审核理由 · {selected.reason}</p>}
          {selected.status === "pending" && <div className="space-y-2">
            <Input aria-label="审核理由" placeholder="填写审核理由" maxLength={2000} value={reason} onChange={event => setReason(event.target.value)} />
            <div className="flex gap-2">
              <Button size="sm" disabled={busy || !reason.trim() || selected.kind === "unresolved_fact" || selected.base_release_id !== (current?.id ?? null)}
                onClick={() => void update(`admin/proposals/${selected.id}/decision`, { status: "approved", reason: reason.trim() }, "候选已批准。")}>批准</Button>
              <Button size="sm" variant="outline" disabled={busy || !reason.trim()}
                onClick={() => void update(`admin/proposals/${selected.id}/decision`, { status: "rejected", reason: reason.trim() }, "候选已拒绝。")}>拒绝</Button>
            </div>
          </div>}
        </div>}
      </section>
      <div className="space-y-5">
        <section className="rounded-lg border bg-card p-4">
          <h3 className="mb-3 font-semibold">本体版本差异</h3>
          <label className="block text-sm">比较基线
            <select aria-label="比较基线" value={compareId} onChange={event => { setCompareId(event.target.value); setBaseline(null); }}
              className="bg-background ml-2 rounded border p-2">
              <option value="">选择旧版本</option>
              {versions.filter(item => item.id !== current?.id).map(item => <option key={item.id} value={item.id}>{releaseLabel(item)}</option>)}
            </select>
          </label>
          <div className="mt-3 text-sm">{changes.map(change => <div key={change.id} className="border-b py-2 last:border-b-0">
            <Badge variant="outline" className="mr-2">{change.state}</Badge>{change.item.kind} · {change.item.label}
          </div>)}
          {!changes.length && <p className="text-muted-foreground">{compareId ? baseline ? "所选版本的本体定义相同。" : "正在读取比较版本…" : "选择旧版本后，显示相对当前版的概念、关系和术语变更。"}</p>}</div>
        </section>
        <section className="rounded-lg border bg-card p-4">
          <h3 className="mb-3 font-semibold">当前本体</h3>
          {current ? <div className="grid gap-5 lg:grid-cols-2">
            <div><h4 className="mb-2 text-sm font-medium">概念类型</h4>{current.ontology.concepts.map(item =>
              <details className="border-b py-2 text-sm" key={item.id}><summary>{item.label}</summary>
                <p className="text-muted-foreground mt-1">{item.definition}{item.parent_id && ` · 上位类型：${current.ontology.concepts.find(type => type.id === item.parent_id)?.label ?? item.parent_id}`}</p>
              </details>)}</div>
            <div><h4 className="mb-2 text-sm font-medium">关系类型</h4>{current.ontology.relations.map(item =>
              <details className="border-b py-2 text-sm" key={item.id}><summary>{item.label}</summary>
                <p className="text-muted-foreground mt-1">{[item.domain,item.range].map(id => current.ontology.concepts.find(type => type.id === id)?.label ?? id).join(" → ")}</p>
                <p className="text-muted-foreground mt-1">{item.definition}</p>
              </details>)}</div>
          </div> : <p className="text-muted-foreground text-sm">发布初始本体后可查看当前类型与关系。</p>}
        </section>
      </div>
    </div>
  </>;
}
