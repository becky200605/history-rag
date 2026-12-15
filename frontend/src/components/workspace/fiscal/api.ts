import type { KnowledgeStructuredPage } from "@/core/knowledge/api";

export type Release = { id: string; label?: string; parent_id?: string; created_at: string };
export type Concept = { id: string; label: string; definition: string; parent_id?: string };
export type Relation = Concept & { domain: string; range: string; required_qualifiers: string[] };
export type Ontology = { concepts: Concept[]; relations: Relation[]; terms: { id: string; label: string }[] };
export type Entity = { entity_id: string; label: string; type_id: string; identity_period?: string; identity_region?: string };
export type Edge = {
  fact_id: string;
  label: string;
  assertion_kind: string;
  qualifiers: Record<string, string | number>;
  evidence_ids: string[];
};
export type Evidence = {
  evidence_id: string;
  filename: string;
  source_title: string;
  pdf_page_no: number;
  printed_page?: string;
  paragraph_no?: number;
  paragraph_id?: string;
  excerpt: string;
  reviewed_text?: string;
  bbox?: KnowledgeStructuredPage["paragraphs"][number]["bbox"];
  page_meta?: KnowledgeStructuredPage["page_meta"];
  pdf_url: string;
  locator_url: string;
  page_image_url: string;
};
export type Candidate = {
  id: string;
  kind: string;
  status: string;
  base_release_id: string | null;
  published_release_id?: string;
  reason?: string;
  body: { subject?: Entity; object?: Entity; predicate_id?: string; concepts?: Concept[]; relations?: Relation[]; terms?: Concept[]; validation_error?: string; qualifiers?: Edge["qualifiers"] };
  evidence: Evidence[];
};
export type Catalog = { release_id: string | null; releases: Release[]; entities: Entity[]; concepts: Concept[] };
export type SearchResponse = {
  release_id: string;
  paths: { nodes: Entity[]; edges: Edge[] }[];
  text_hits: { filename: string; excerpt: string; pdf_page_no?: number }[];
  status: string;
  text_status: string;
  warnings: string[];
};

export async function fiscalRequest<T>(credential: string, path: string, body?: unknown): Promise<T> {
  const response = await fetch(`/api/fiscal/${path}`, {
    method: body === undefined ? "GET" : "POST",
    headers: { Authorization: `Bearer ${credential}`, "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
  });
  const result = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = typeof result?.detail === "string" ? result.detail : `请求失败（${response.status}）`;
    throw new Error(detail);
  }
  return result as T;
}

export const releaseLabel = (release: Release) => release.label ?? release.id.slice(0, 10);
export const errorText = (error: unknown) => error instanceof Error ? error.message : "请求失败";
