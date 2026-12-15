"""从 Gateway 容器验证当前 Embedding 和现有 Qdrant 集合。"""

from openai import APIConnectionError, APIStatusError
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse
from qdrant_client.models import VectorParams

from src.community.knowledge_base.retriever import get_embedding_model, get_qdrant_client
from src.config.app_config import get_app_config
from src.config.knowledge_base_config import get_knowledge_base_config


def main() -> int:
    try:
        get_app_config()
    except Exception as exc:
        print(f"[失败] 项目配置无法加载（{type(exc).__name__}）")
        return 1

    dimension = None
    try:
        dimension = len(get_embedding_model(timeout_seconds=8).embed_query("财政史连接验证"))
        if dimension <= 0:
            raise ValueError("空向量")
        print(f"[通过] Embedding 返回 {dimension} 维向量", flush=True)
    except APIStatusError as exc:
        print(f"[失败] Embedding 服务返回 HTTP {exc.status_code}", flush=True)
    except APIConnectionError:
        print("[失败] 无法连接 Embedding 服务", flush=True)
    except Exception as exc:
        print(f"[失败] Embedding 调用异常（{type(exc).__name__}）", flush=True)

    qdrant = get_knowledge_base_config().qdrant
    if qdrant.mode != "server" or not qdrant.url:
        print("[失败] 未配置原有远程 Qdrant")
        return 1

    try:
        collection = get_qdrant_client(timeout_seconds=8).get_collection(qdrant.collection_name)
    except UnexpectedResponse as exc:
        detail = "找不到现有集合" if exc.status_code == 404 else f"服务返回 HTTP {exc.status_code}"
        print(f"[失败] Qdrant · {detail}")
        return 1
    except ResponseHandlingException as exc:
        print(f"[失败] 无法读取 Qdrant 集合（{type(exc.source).__name__}）")
        return 1
    except Exception as exc:
        print(f"[失败] Qdrant 调用异常（{type(exc).__name__}）")
        return 1

    vectors = collection.config.params.vectors
    unnamed = vectors.get("") if isinstance(vectors, dict) else vectors
    if not isinstance(unnamed, VectorParams):
        print("[失败] Qdrant 集合缺少当前检索使用的默认向量")
        return 1

    print(f"[通过] 已读取 Qdrant 集合，向量维数 {unnamed.size}")
    if dimension is None:
        return 1
    if dimension != unnamed.size:
        print("[失败] Embedding 与现有集合维数不一致")
        return 1
    print("[通过] Embedding 与现有集合维数一致")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
