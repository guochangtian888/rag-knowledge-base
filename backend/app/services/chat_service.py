from collections.abc import AsyncIterator
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundException
from app.core.logger import get_logger
from app.db.models import Conversation, Message, AnswerCitation
from app.db.repositories.citation_repo import AnswerCitationRepository
from app.db.repositories.conversation_repo import ConversationRepository
from app.db.session import AsyncSessionLocal
from app.retrieval.vector_retriever import RetrievedChunk
from app.workflows.nodes import (
    load_context, normalize_query, retrieve, stream_generate,route_query
)
from app.workflows.graph import get_rag_graph
from app.workflows.nodes import load_context, stream_generate
from app.workflows.rag_state import RAGState

logger = get_logger(__name__)


def _serialize_citation(chunk: RetrievedChunk, ordinal: int) -> dict:
    """ citations SSE事件载载荷格式 （与前端约定一致）。
    ordinal 必须显示传入：与prompt中给LLM 看到的[片段N]编号一致
    前端按这个数字渲染 [N] 角标，避免后续顺序丢失导致引用串号。
    """
    return {
        "ordinal": ordinal,
        "chunk_id": str(chunk.chunk_id),
        "document_id": str(chunk.document_id),
        "document_name": chunk.document_name,
        "page_no": chunk.page_no,
        "section_path": chunk.section_path,
        "score": round(chunk.score, 4),
        "quote": chunk.content,
        "retrieval_meta": _build_retrieval_meta(chunk),
    }

def _build_query_route_payload(state: RAGState) -> dict:
    """ SSE / metadata 共用的 query_route 载荷格式。
    始终携带 4 个可选字段（None也保留），前端可根据此判断展示哪种调试面板。
    """
    return {
        "route": state.get("route","original"),
        "query": state.get("query",""),
        "rewritten_query": state.get("rewritten_query"),
        "hyde_answer": state.get("hyde_answer"),
        "multi_queries": state.get("multi_queries"),
    }

def _build_retrieval_meta(chunk: RetrievedChunk) -> dict:
    """ 混合检索调试元数据 """
    return {
        "sources": list(chunk.sources),
        "vector_rank": chunk.vector_rank,
        "vector_score": (
            round(chunk.vector_score, 4) if chunk.vector_score is not None else None
        ),
        "keyword_rank": chunk.keyword_rank,
        "keyword_score": (
            round(chunk.keyword_score, 4) if chunk.keyword_score is not None else None
        ),
        # rrf_score 保留6位是因为它本身很小，保留4位会丢精度
        "rrf_score": (
            round(chunk.rrf_score, 6) if chunk.rrf_score is not None else None
        ),
    }


def _serialize_agent_steps(state: RAGState) -> list[dict]:
    """SSE / metadata 共用的 agent_steps 载荷格式。
    state 内字段全部用原生 Python 类型，直接 JSON 序列化即可；这里做一层显示拷贝
    避免后续节点继续追加时影响已发出的事件 / 已持久化的 metadata。
    """
    return [dict(step) for step in state.get("agent_steps", [])]


class ChatService:
    """ 注意：
    - 非流式接口（创建会话/历史）使用fastAPI注入的请求级session
    - 流式问答使用独立的session（与请求生命周期解耦），由stream_anwer 内部管理
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_conversation(self, title: str = "新对话") -> Conversation:
        repo = ConversationRepository(self.session)
        conversation = await repo.create(title=title)
        await self.session.commit()
        await self.session.refresh(conversation)
        return conversation

    async def get_conversation(self, conversation_id: UUID) -> Conversation:
        repo = ConversationRepository(self.session)
        conversation = await repo.get(conversation_id)
        if conversation is None:
            raise NotFoundException("会话不存在")
        return conversation

    async def list_messages(self, conversation_id: UUID) -> tuple[Conversation, list[Message]]:
        # 先校验会话存在，避免 “空会话” 和 “会话不存在” 被混淆
        conversation = await self.get_conversation(conversation_id)
        repo = ConversationRepository(self.session)
        messages = await repo.list_message(conversation_id)
        return conversation, messages

    async def _persist_user_message(self, state: RAGState, session: AsyncSession) -> None:
        """ 流式开始前先把user消息落库并commit
        必须在load_context之后调用：load_context读到的“历史消息”不应该包含本轮提问。
        """
        repo = ConversationRepository(session)
        user_msg = ConversationRepository.make_user_message(
            state["conversation_id"], content=state["question"],
        )
        await repo.add_message([user_msg])
        await self.session.commit()
        state["user_message_id"] = user_msg.id

    async def _persist_assistant_message(self, state: RAGState, session: AsyncSession) -> None:
        """ 流式生成结束后落库assistant消息及其引用，单事务保证两者原子性。"""
        conv_repo = ConversationRepository(session)
        cita_repo = AnswerCitationRepository(session)

        assistant_msg = ConversationRepository.make_assistant_message(
            state["conversation_id"],
            content=state["answer"],

            # 把query路由结果持久化到metadata字段，刷新历史时前端调试面板还能继续展示
            extra_metadata={
                "refused": bool(state.get("refused")),
                "query_route": _build_query_route_payload(state),
                "agent_steps": _serialize_agent_steps(state),
            }
        )
        await conv_repo.add_message([assistant_msg])

        if not state.get("refused"):
            citations = [
                AnswerCitation(
                    message_id=assistant_msg.id,
                    ordinal=ordinal,
                    document_id=chunk.document_id,
                    chunk_id=chunk.chunk_id,
                    document_name=chunk.document_name,
                    page_no=chunk.page_no,
                    quote=chunk.content,
                    retrieval_meta=_build_retrieval_meta(chunk),
                )
                for ordinal, chunk in enumerate(
                    state.get("retrieved_chunks", []), start=1
                )
            ]
            await cita_repo.bulk_add(citations)
        await self.session.commit()
        state["assistant_message_id"] = assistant_msg.id

    async def stream_answer(
            self,
            conversation_id: UUID,
            question: str
    ) -> AsyncIterator[dict]:
        logger.info(f"=== [RAG Start] 会话 {conversation_id} 开始处理问题: {question} ===")

        # 校验会话存在用service自带的session：流式跑独立session
        await self.get_conversation(conversation_id)

        async with AsyncSessionLocal() as session:
            try:
                state: RAGState = {
                    "conversation_id": conversation_id,
                    "question": question,
                }

                # 1. 加载上下文（仅历史消息，本轮user尚未入库）
                # load_context 是唯一需要 DB session 的节点，由 service 先填好再交给图
                state.update(await load_context(state, session))

                # 2. 跑 RAG 子图：normalize_query -> route_query -> 检索决策循环
                final_state = await get_rag_graph().ainvoke(state)
                state.update(final_state) # type: ignore[arg-type]

                # 3. user 消息落库
                await self._persist_user_message(state, session)

                yield {
                    "event": "message_start",
                    "data": {"user_message_id": str(state["user_message_id"])},
                }

                # 把query路由结果推给前端调试面板（始终发送，前端按route选择渲染）
                yield {
                    "event": "query_route",
                    "data": _build_query_route_payload(state),
                }

                yield {
                    "event": "agent_steps",
                    "data": {"steps": _serialize_agent_steps(state)},
                }

                is_refused = state.get("refused", False)

                # 拒答路径下不下发 citations，retrieved_chunks 可能还残留 agent 循环
                # 中途某一轮的候选（被 observe_context 判为不足），但语义上既然已经拒答
                # 前端就不该展示这些参考资料
                citations_payload = (
                    []
                    if state.get("refused")
                    else [
                        _serialize_citation(c, ordinal=i)
                        for i, c in enumerate(
                            state.get("retrieved_chunks", []),start=1
                        )
                    ]
                )
                yield {
                    "event": "citations",
                    "data": {"citations": citations_payload},
                }

                # 4. 生成逻辑
                if is_refused:
                    logger.info("[Step 4] 触发拒答逻辑，返回预设文案")
                    yield {
                        "event": "token",
                        "data": {"delta": state["answer"]},
                    }
                else:
                    logger.info("[Step 4] 开始调用 LLM 进行流式生成...")
                    answer_parts: list[str] = []
                    async for delta in stream_generate(state):
                        answer_parts.append(delta)
                        yield {"event": "token", "data": {"delta": delta}}

                    state["answer"] = "".join(answer_parts)
                    # 重点观察：大模型最终生成的完整文本
                    logger.info(f"[Step 4] LLM 生成完毕，完整回答: {state['answer'][:100]}...")

                # 5. assistant 消息+ citations 同事务落库
                await self._persist_assistant_message(state, session)
                logger.info(f"=== [RAG End] 会话 {conversation_id} 处理结束 ===")

                yield {
                    "event": "message_end",
                    "data": {
                        "message_id": str(state["assistant_message_id"]),
                        "refused": bool(state.get("refused")),
                    }
                }
            except Exception as exc:
                logger.exception(f"!!! [RAG Error] 会话 {conversation_id} 处理异常: {str(exc)}")
                await session.rollback()
                yield {
                    "event": "error",
                    "data": {
                        "code": "chat_stream_failed",
                        "message": str(exc).strip() or "问答处理失败"
                    },
                }
