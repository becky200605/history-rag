"""Read-only search of the history-rag Qdrant collection."""
import os
from pathlib import Path
from urllib.parse import quote

import httpx
import yaml
from fastapi import HTTPException


def _configured(value):
    if isinstance(value, str) and value.startswith("${") and value.endswith("}"):
        name, _, default = value[2:-1].partition(":-")
        return os.getenv(name, default)
    return value


async def vector_search(data):
    if not os.getenv("QDRANT_URL") or data.get("folder_path"):
        return None
    default = Path(__file__).with_name("archive.example.yaml")
    path = Path(os.getenv("MODULE1_HISTORY_CONFIG", str(default)))
    stage = "configuration"
    try:
        kb = yaml.safe_load(path.read_text(encoding="utf-8"))["knowledge_base"]
        embedding = kb["embedding"]
        collection = os.getenv("QDRANT_COLLECTION_NAME") or _configured(kb["qdrant"]["collection_name"])
        embedding_key = os.getenv("OPENAI_API_KEY") or _configured(embedding.get("api_key"))
        if not embedding_key:
            raise ValueError("Missing embedding credential")
        headers = {"Authorization": "Bearer " + embedding_key}
        qdrant_key = os.getenv("QDRANT_API_KEY") or _configured(kb["qdrant"].get("api_key"))
        retrieval = kb.get("retrieval", {})
        request = {"limit": int(retrieval.get("top_k", 3)), "with_payload": True}
        threshold = float(retrieval.get("score_threshold", 0))
        if threshold:
            request["score_threshold"] = threshold
        if data.get("doc_ids"):
            request["filter"] = {"must": [{"key": "metadata.doc_id", "match": {"any": data["doc_ids"]}}]}
        async with httpx.AsyncClient(timeout=20) as client:
            stage = "embedding"
            response = await client.post(
                embedding["api_base"].rstrip("/") + "/embeddings", headers=headers,
                json={"model": embedding["model"], "input": data["query"].strip()},
            )
            response.raise_for_status()
            request["query"] = response.json()["data"][0]["embedding"]
            stage = "Qdrant"
            url = os.environ["QDRANT_URL"].rstrip("/") + "/collections/" + quote(collection, safe="") + "/points/query"
            qdrant_headers = {"api-key": qdrant_key} if qdrant_key else {}
            response = await client.post(url, headers=qdrant_headers, json=request)
            response.raise_for_status()
            points = response.json()["result"]["points"]
            if not points and request.pop("score_threshold", None) is not None:
                response = await client.post(url, headers=qdrant_headers, json=request)
                response.raise_for_status()
                points = response.json()["result"]["points"]
    except httpx.HTTPStatusError as exc:
        raise HTTPException(502, f"Archive {stage} returned HTTP {exc.response.status_code}") from None
    except (OSError, httpx.RequestError, yaml.YAMLError, ValueError, TypeError, IndexError, KeyError):
        raise HTTPException(503, f"Archive {stage} is unavailable or misconfigured") from None

    hits = []
    for point in points:
        payload = point.get("payload") or {}
        metadata = payload.get("metadata") or {}
        hits.append({
            **{key: metadata.get(key) for key in (
                "doc_id", "filename", "title", "page_no", "pdf_page_no", "book_page_no",
                "paragraph_no", "paragraph_id", "source_url",
            )},
            "excerpt": payload.get("page_content"), "source": metadata.get("source"),
            "score": point.get("score"), "data_source": "qdrant",
        })
    return hits
