from app.core.config import settings
from app.llm.prompts import REFUSAL_ANSWER
from app.retrieval.hybrid_retriever import HybridRetriever
from app.retrieval.vector_retriever import RetrievedChunk
from app.workflows.rag_state import RAGState


def _should_refuse(chunks: list[RetrievedChunk]) -> bool:
    """ 混合检索后的拒答判定：仅看 top1 的语义相关度。"""
    if not chunks:
        return True
    top = chunks[0]
    if top.vector_score is None:
        return True # top1 仅命中关键词路，缺乏语义佐证
    return top.vector_score < settings.retrieval_min_score


async def retrieve(state: RAGState) -> RAGState:
    retriever = HybridRetriever()
    recall_top_k = settings.retrieval_recall_top_k
    final_top_k = settings.retrieval_top_k

    if state.get("route") == "multi_query" and state.get("multi_queries"):
        # 各子路查询独立召回，再合并：不在这里做 PRF 留给下一期
        # 各子查询独立走 hybrid 检索，再合并：不做嵌套 RRF
        bundles: list[list[RetrievedChunk]] = []
        for sub_query in state.get("multi_queries") or []:
            bundles.append(
                await retriever.search(
                    sub_query,
                    recall_top_k=recall_top_k,
                    final_top_k=final_top_k,
                )
            )
        chunks = _merge_chunks(bundles, top_k=final_top_k)
    else:
        chunks = await retriever.search(
            state['query'],
            recall_top_k=recall_top_k,
            final_top_k=final_top_k,
        )

    # 检索为空/ 最高相似度过低 -》直接拒答，不再调用 LLM
    refused = _should_refuse(chunks)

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
    同一个chunk可能在多条子查询都命中:保留RRF分最高的那条，
    再整体按RRF分降序取前top_k
    """
    best: dict[str, RetrievedChunk] = {}
    for bundle in bundles:
        for chunk in bundle:
            key = str(chunk.chunk_id)
            prev = best.get(key)
            if prev is None or (chunk.rrf_score or 0.0) > (prev.rrf_score or 0.0):
                best[key] = chunk
    ranked = sorted(best.values(), key=lambda item: item.rrf_score or 0.0, reverse=True)
    return ranked[:top_k]
