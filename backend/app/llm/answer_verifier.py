import json
from dataclasses import dataclass

from app.llm.models import get_chat_model
from app.llm.prompts import build_verify_answer_messages, format_context
from app.retrieval.vector_retriever import RetrievedChunk
from app.core.logger import get_logger

logger = get_logger(__name__)


@dataclass
class VerifierResult:
    """answer_verifier 单次校验结果。
    verifier=true 时 reason 可能是空字符串（不需要解释为什么通过）
    """
    verified: bool
    reason: str


def _parse_result(raw: str) -> VerifierResult:
    """解析 LLM JSON 输出。任何字段非法 -》降级 verified=true。"""
    text = raw.strip()
    # 容错，模型偶尔会把 JSON 包在 ```json...```里
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
        text = text.strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        logger.warning("answer verified JSON 解析失败，降级 verified=true:raw=%r", raw)

    if not isinstance(data, dict):
        return VerifierResult(verified=True, reason="verified_parse_failed")

    verified_raw = data.get("verified")
    # 严格只认布尔值：字符串 "true" / 1 等都视作非法，避免歧义
    if not isinstance(verified_raw, bool):
        logger.warning(
            "answer verifier 返回 verified 字段非布尔，降级 verified=true:raw=%r",raw
        )
        return VerifierResult(verified=True, reason="verified_invalid_failed")

    reason = str(data.get("reason") or "").strip()
    return VerifierResult(verified=verified_raw, reason=reason)


def _extract_text(content: str | list[str | dict]) -> str:
    """兼容 langchain ChatModel 的 content 联合类型。"""
    if isinstance(content, str):
        return content
    return "".join(part.get("text","") for part in content if isinstance(part, dict))


class AnswerVerifier:
    """LLM 答案可信度校验器"""
    async def verify(
            self,
            question: str,
            answer: str,
            chunks: list[RetrievedChunk],
    ) -> VerifierResult:
        # 没有引用候选时不做校验，要么是拒答场景（service 已经标 refused），
        # 要么是异常路径，校验也没有参考片段可对照
        if not chunks or not answer.strip():
            return VerifierResult(verified=True, reason="")

        messages = build_verify_answer_messages(
            question=question,
            answer=answer,
            chunks_text=format_context(chunks),
        )

        try:
            response = await get_chat_model().ainvoke(messages)
            raw = _extract_text(response.content).strip()
            return _parse_result(raw)
        except Exception:
            logger.exception(
                "answer verifier 调用失败，降级 verified=True: question=%r",question
            )
            # 因为 verify 本身是加分项，模型抖动时宁愿放过疑似不支撑的答案，
            # 也不能因为校验器挂掉让所有问答都被强制覆盖成拒答
            return VerifierResult(verified=True,reason="verified_exception")



_verifier: AnswerVerifier | None = None

def get_answer_verifier() -> AnswerVerifier | None:
    global _verifier
    if _verifier is None:
        _verifier = AnswerVerifier()
    return _verifier