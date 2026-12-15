"""Search a published graph and keep legacy text hits separate from reviewed evidence."""

import logging
import re
from collections import defaultdict
from collections.abc import Callable

from .pipeline import normalize

logger = logging.getLogger(__name__)
SOURCES = {"民国财政史 (杨荫溥).pdf", "95.江西区盐专卖法规汇编.pdf"}
SPECIFIC_APPROVAL = re.compile(r"(某|哪家|哪一家|具体|这家|该店|哪间).{0,24}(获准|获批|批准|营业|开业|获证)|(?:实际|已经)(?:获准|获批|开业|领证)")


YEAR = re.compile(r"(?<!\d)(1[6-9]\d{2}|20\d{2})(?!\d)")
YEAR_RANGE = re.compile(r"(1[6-9]\d{2}|20\d{2})\s*(?:年)?\s*[至到—–-]\s*(1[6-9]\d{2}|20\d{2})")
PERIODS = {"晚清": (1840, 1911), "清代": (1644, 1911), "清朝": (1644, 1911),
           "民国": (1912, 1949), "北洋时期": (1912, 1928), "抗战": (1931, 1945)}
REGION = re.compile(r"江西|山西|山东|河北|河南|湖北|湖南|江苏|浙江|福建|广东|广西|安徽|云南|四川|贵州|陕西|甘肃|青海|宁夏|新疆|西藏|内蒙古|黑龙江|吉林|辽宁|北京|天津|上海|重庆")


def requested_period(query: str) -> tuple[int, int] | None:
    if match := YEAR_RANGE.search(query):
        start, end = map(int, match.groups())
        return min(start, end), max(start, end)
    if match := YEAR.search(query):
        year = int(match[0])
        return year, year
    return next((period for name, period in PERIODS.items() if name in query), None)


def matches_scope(fact: dict, period: tuple[int, int] | None, regions: set[str]) -> bool:
    qualifiers = fact["qualifiers"]
    if period:
        evidence_period = requested_period(qualifiers.get("time") or "")
        if not evidence_period or evidence_period[0] > period[1] or evidence_period[1] < period[0]:
            return False
    return not regions or bool(regions.intersection(REGION.findall(qualifiers.get("region") or "")))


def legacy_text_search(query: str) -> list[dict]:
    from src.community.knowledge_base.retriever import get_retriever

    results = get_retriever().search(query, doc_ids=sorted(SOURCES), scopes=["global"])
    hits = []
    for result in results:
        meta = result.get("metadata") or {}
        filename = meta.get("filename") or result.get("filename")
        if filename in SOURCES:
            hits.append(
                {
                    "filename": filename,
                    "pdf_page_no": meta.get("pdf_page_no"),
                    "paragraph_no": meta.get("paragraph_no"),
                    "excerpt": result["content"][:500],
                }
            )
    return hits


def graph_paths(release, query, entity_id, max_hops, limit):
    terms = {term["id"]: term for term in release["ontology"]["terms"]}
    haystack = normalize(query)
    outgoing = defaultdict(list)
    labels = {relation["id"]: relation["label"] for relation in release["ontology"]["relations"]}
    seeds = set()
    period = requested_period(query)
    regions = set(REGION.findall(query))
    for fact in release["facts"]:
        if not matches_scope(fact, period, regions):
            continue
        outgoing[fact["subject"]["entity_id"]].append(fact)
        for entity in (fact["subject"], fact["object"]):
            names = [entity["label"], *terms.get(entity["term_id"], {}).get("aliases", [])]
            if entity_id == entity["entity_id"] or (entity_id is None and any(normalize(name) in haystack for name in names)):
                seeds.add(entity["entity_id"])
    paths = []
    for edges in outgoing.values():
        for first in edges:
            start = first["subject"]["entity_id"]
            middle = first["object"]["entity_id"]
            if start == middle:
                continue
            if seeds & {start, middle}:
                paths.append([first])
            if max_hops == 2:
                for second in outgoing.get(middle, ()):
                    end = second["object"]["entity_id"]
                    if end not in {start, middle} and seeds & {start, middle, end}:
                        paths.append([first, second])
    paths.sort(
        key=lambda path: (
            -len(path),
            -len({e["source_doc_id"] for fact in path for e in fact["evidence"]}),
            path[-1]["qualifiers"].get("sequence", 0),
            [fact["fact_id"] for fact in path],
        )
    )
    return [
        {
            "nodes": [path[0]["subject"], *(fact["object"] for fact in path)],
            "edges": [
                {
                    "fact_id": fact["fact_id"],
                    "predicate_id": fact["predicate_id"],
                    "label": labels[fact["predicate_id"]],
                    "direction": "forward",
                    "qualifiers": fact["qualifiers"],
                    "assertion_kind": fact["assertion_kind"],
                    "evidence_ids": [e["evidence_id"] for e in fact["evidence"]],
                }
                for fact in path
            ],
        }
        for path in paths[:limit]
    ]


def search_release(
    release: dict,
    query: str,
    *,
    entity_id: str | None = None,
    max_hops: int = 2,
    limit: int = 5,
    text_search: Callable[[str], list[dict]] | None = legacy_text_search,
):
    actual_approval = bool(SPECIFIC_APPROVAL.search(query))
    paths = [] if actual_approval else graph_paths(release, query, entity_id, max_hops, limit)
    warnings = ["逐跳使用原证据和各自时间限定。法规描述规定的条件，史著记述与统计观察各有其覆盖范围。"]
    if actual_approval:
        warnings.append("当前审核语料没有具体店铺获准或实际营业的审核证据。")
    elif not paths:
        warnings.append("该版本中没有与问题或指定实体匹配的已发布事实。正文候选只能用于进一步查找。")
    try:
        hits = text_search(query) if text_search is not None else []
        text_status = "not_run" if text_search is None else "ok" if hits else "no_hits"
    except Exception:
        logger.warning("Legacy fiscal text search unavailable", exc_info=True)
        hits, text_status = [], "unavailable"
    if text_status != "ok" and paths:
        warnings.append("可通过图谱每一跳的证据标识回查原文。")
    selected = {edge["fact_id"] for path in paths for edge in path["edges"]}
    graph_anchors = {
        (item["filename"], item["pdf_page_no"], item["paragraph_no"])
        for fact in release["facts"] if fact["fact_id"] in selected
        for item in fact["evidence"]
    }
    unique = {}
    for hit in hits:
        anchor = (hit["filename"], hit.get("pdf_page_no"), hit.get("paragraph_no"))
        if anchor not in graph_anchors:
            unique.setdefault((*anchor, hit["excerpt"] if anchor[1] is None else ""), hit)
    status = "partial" if paths and text_status == "unavailable" else "ok" if paths else "no_evidence"
    return {
        "release_id": release["id"],
        "status": status,
        "text_status": text_status,
        "paths": paths,
        "text_hits": list(unique.values())[:limit],
        "warnings": warnings,
    }


def find_evidence(release: dict, evidence_id: str):
    matches = [fact for fact in release["facts"] if any(e["evidence_id"] == evidence_id for e in fact["evidence"])]
    if not matches:
        raise KeyError(evidence_id)
    evidence = next(e for e in matches[0]["evidence"] if e["evidence_id"] == evidence_id)
    return {
        **evidence,
        "release_id": release["id"],
        "fact_ids": [fact["fact_id"] for fact in matches],
        "reader_url": evidence["pdf_url"],
    }
