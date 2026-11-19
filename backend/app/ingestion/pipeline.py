from uuid import UUID

from app.core.logger import get_logger
from app.db.models import DocumentChunk,DocumentStatus
from app.db.repositories.chunk_repo import DocumentChunkRepository
from app.db.repositories.document_repo import DocumentRepository
from app.db.session import AsyncSessionLocal

from app.ingestion import embedder,parser,splitter
from app.storage.file_service import get_file_service

logger = get_logger(__name__)

async def _set_status(
        document_id: UUID,
        status: DocumentStatus,
        *,
        error_message: str | None = None,
) -> None:
    """ 状态变更独立事务：避免长事务、保证前端轮询能立即看到中间状态。"""
    async with AsyncSessionLocal() as session:
        repo = DocumentRepository(session)
        await repo.update_status(document_id,status,error_message=error_message)
        await session.commit()

async def ingest_document(document_id: UUID) -> None:
    """执行完整入库流程。"""
    logger.info("ingest start: document_id=%s", document_id)

    try:
        async with AsyncSessionLocal() as session:
            doc_repo = DocumentRepository(session)
            document = await doc_repo.get_by_id(document_id)
            if document is None:
                logger.warning("document not found, skip ingest: %s", document_id)
                return

            object_key = document.cos_object_key
            filename = document.name

            await _set_status(document_id, DocumentStatus.PARSING)
            content = await get_file_service().download(object_key)
            documents = await parser.parse(filename, content)

            await _set_status(document_id, DocumentStatus.INDEXING)
            chunks = splitter.split(documents)
            if not chunks:
                raise ValueError("切分后没有任何 chunk，请检查文档内容")

            logger.info("文档切分完成，共切出 %d 个 chunk，开始获取 Embedding 模型实例...", len(chunks))

            embedding_model = embedder.get_embeddings()

            logger.info("获取到的 Embedding 模型实例为: %s", embedding_model)

            # 3. 判空保护：如果模型没加载出来，直接跳过向量化
            if embedding_model is None:
                raise ValueError("Embedding 模型初始化失败，无法生成向量。请检查 Embedder 的环境配置！")

            if embedding_model is None:
                # 如果模型为空，直接抛出明确的异常，方便你排查
                raise ValueError("Embedding 模型初始化失败，返回了 None！请检查后端环境配置或模型服务是否正常启动。")

            # 4. 正常调用向量计算
            embeddings = await embedding_model.aembed_documents(
                [c.page_content for c in chunks]
            )

            logger.info("Embedding 计算成功，生成了 %d 个向量，准备入库...", len(embeddings))

            # embeddings = await embedder.get_embeddings().aembed_documents(
            #     [c.page_content for c in chunks]
            # )

            async with AsyncSessionLocal() as session:
                chunk_repo = DocumentChunkRepository(session)
                await chunk_repo.bulk_add(
                    [
                        DocumentChunk(
                            document_id=document_id,
                            content=c.page_content,
                            embedding=vec,
                            page_no=c.metadata.get("page_no"),
                            section_path=c.metadata.get("section_path"),
                            chunk_index=c.metadata["chunk_index"],
                            chunk_hash=c.metadata["chunk_hash"],
                            extra_metadata=c.metadata,
                        )
                        for c, vec in zip(chunks, embeddings, strict=True)
                    ]
                )
                await session.commit()

            await _set_status(document_id, DocumentStatus.READY, error_message=None)
            logger.info("ingest done: document_id=%s, chunks=%d", document_id, len(chunks))

    except Exception as exc:
        logger.exception("ingest failed: document_id=%s", document_id)
        # 失败信息直接展示给用户，截断避免超长堆栈污染
        message = str(exc).strip() or exc.__class__.__name__
        await _set_status(document_id, DocumentStatus.FAILED, error_message=message[:500])







