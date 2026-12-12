from dataclasses import dataclass, field
from uuid import UUID

from langsmith import traceable
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.chunk_repo import DocumentChunkRepository
from app.ingestion.embedder import get_embeddings


@dataclass(frozen=True)
class RetrievedChunk:
    """ 检索结果中单个 chunk 的展示视图。 """
    chunk_id: UUID
    document_id: UUID
    document_name: str
    content: str
    page_no: int | None
    section_path: str | None
    score: float
    sources: tuple[str, ...] = field(default_factory=tuple)
    vector_rank: int | None = None
    vector_score: float | None = None
    keyword_rank: int | None = None
    keyword_score: float | None = None
    rrf_score: float | None = None
    rerank_score: float | None = None


class VectorRetriever:
    def __init__(self, session: AsyncSession) -> None:
        self.chunk_repo = DocumentChunkRepository(session)

    @traceable(name="VectorRetriever.search", run_type="retriever")
    async def search(
            self, query: str, top_k: int, *, permission_tags: list[str] | None = None
    ) -> list[RetrievedChunk]:
        embedding = await get_embeddings().aembed_query(query)
        rows = await self.chunk_repo.vector_search(
            embedding, top_k, permission_tags=permission_tags
        )

        return [
            RetrievedChunk(
                chunk_id=chunk.id,
                document_id=chunk.document_id,
                document_name=chunk.document.name,
                content=chunk.content,
                page_no=chunk.page_no,
                section_path=chunk.section_path,
                score=1.0 - distance,
                sources=("vector",),
                vector_rank=rank,
                vector_score=1.0 - distance,
            )
            for rank, (chunk, distance) in enumerate(rows, start=1)
        ]