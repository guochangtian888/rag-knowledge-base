from app.core.config import settings
from app.retrieval.vector_retriever import VectorRetriever, RetrievedChunk
from app.workflows.rag_state import RAGState
from sqlalchemy.ext.asyncio import AsyncSession

from app.llm.prompts import REFUSAL_ANSWER


async def retrieve(state: RAGState, session: AsyncSession) -> RAGState:
    retriever = VectorRetriever(session)
    top_k = settings.retrieval_top_k
    if state.get("route") == "multi_query" and state.get("multi_queries"):
        # 各子路查询独立召回，再合并：不在这里做 PRF 留给下一期
        bundles: list[list[RetrievedChunk]] = []
        for sub_query in state.get("multi_queries") or []:
            bundles.append(await retriever.search(sub_query, top_k))
        chunks = _merge_chunks(bundles, top_k)
    else:
        chunks = await retriever.search(state['query'], top_k)
    # 检索为空/ 最高相似度过低 -》直接拒答，不再调用 LLM
    refused = not chunks or chunks[0].score < settings.retrieval_min_score

    update: RAGState = {
        "retrieved_chunks": chunks,
        "refused": refused,
    }

    if refused:
        update["answer"] = REFUSAL_ANSWER
    return update


def _merge_chunks(
        bundles: list[list[RetrievedChunk]], top_k: int
) -> list[RetrievedChunk]:
    """ 多路召回结果去重 + 取top-k
    同一个chunk可能在多条子查询都命中，这里保留最高score
    整体按 score 降序取前top-k
    """
    best: dict[str, RetrievedChunk] = {}
    for bundle in bundles:
        for chunk in bundle:
            key = str(chunk.chunk_id)
            prev = best.get(key)
            if prev is None or chunk.score > prev.score:
                best[key] = chunk
    ranked = sorted(best.values(), key=lambda item: item.score, reverse=True)
    return ranked[:top_k]
