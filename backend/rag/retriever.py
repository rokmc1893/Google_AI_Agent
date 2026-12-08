from __future__ import annotations

import logging
from typing import Any

from backend.config import get_settings
from backend.law_client import get_law_summary, search_related_laws
from backend.rag.status import get_rag_status
from backend.rag.vector_store import search_similar_chunks

logger = logging.getLogger(__name__)

LAW_SEARCH_TOPICS = (
    ("손해배상 책임 한도", ("손해배상", "책임 한도", "배상책임")),
    ("납품 지연 지체상금", ("지체상금", "지연손해", "납품 지연")),
    ("채무불이행 위약금", ("위약금", "위약벌")),
    ("소프트웨어 지식재산권 저작권", ("지식재산권", "저작권", "소스코드", "특허권")),
    ("용역 계약 해지 정산", ("해지", "해제", "정산")),
    ("용역 검수 대금 지급", ("검수", "잔금", "하도급대금")),
    ("용역 변경 추가 업무 대가", ("추가 업무", "추가 작업", "설계변경", "업무 범위")),
    ("비밀유지 영업비밀", ("비밀유지", "영업비밀")),
)


def build_law_context(
    contract_text: str,
    issues: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """계약에서 파악한 일반 주제로 법령 근거를 검색한다."""
    enabled, chroma_status, _ = get_rag_status()
    settings = get_settings()

    result: dict[str, Any] = {
        "law_context": "",
        "related_laws": [],
        "retrieved_chunks": [],
        "retrieved_docs": [],
        "rag_used": False,
        "chroma_status": chroma_status,
    }

    context = " ".join(
        f"{issue.get('title', '')} {issue.get('description', '')}"
        for issue in (issues or [])[:5]
    ) or contract_text
    queries = [
        topic for topic, keywords in LAW_SEARCH_TOPICS
        if any(keyword in context for keyword in keywords)
    ][:3]

    # 국가법령 API (항상 시도, local fallback 내장)
    seen_ids: set[str] = set()
    for q in queries:
        for law in search_related_laws(q, limit=2):
            lid = law.get("law_id", "")
            if lid in seen_ids:
                continue
            seen_ids.add(lid)
            summary = get_law_summary(lid)
            result["related_laws"].append({**law, "detail": summary.get("summary", "")})

    # Chroma semantic (rag_enabled일 때만)
    if enabled and queries:
        try:
            result["rag_used"] = True
            for q in queries:
                for hit in search_similar_chunks(q, top_k=2):
                    result["retrieved_chunks"].append(hit)
                    meta = hit.get("metadata", {})
                    result["retrieved_docs"].append({
                        "id": meta.get("id", hit.get("id", "")),
                        "category": meta.get("filename", meta.get("category", "RAG")),
                        "clause": meta.get("clause", "검색 조항"),
                        "content": hit.get("content", ""),
                        "keywords": [],
                        "score": hit.get("score", 0),
                    })
        except Exception as exc:
            logger.warning("[RAG] retrieve_law_context chroma failed: %s", exc)
            result["rag_used"] = False

    # law_context 텍스트 조립
    parts: list[str] = []
    if result["related_laws"]:
        parts.append("## 관련 법령 (국가법령정보센터/로컬DB)")
        for law in result["related_laws"][:5]:
            parts.append(f"- {law.get('title')}: {law.get('summary', '')[:400]}")
            if law.get("detail"):
                parts.append(f"  상세: {str(law['detail'])[:300]}")

    if result["retrieved_chunks"]:
        parts.append("## RAG 검색 근거")
        for i, ch in enumerate(result["retrieved_chunks"][:5], 1):
            parts.append(f"{i}. (score={ch.get('score', 0):.2f}) {ch.get('content', '')[:350]}")

    result["law_context"] = "\n".join(parts)
    if not result["law_context"] and not settings.law_api_key.strip():
        result["law_context"] = "(법령 RAG 비활성 - 규칙/키워드 fallback 사용)"

    logger.info(
        "[RAG] context_len=%s laws=%s chunks=%s rag_used=%s",
        len(result["law_context"]),
        len(result["related_laws"]),
        len(result["retrieved_chunks"]),
        result["rag_used"],
    )
    return result
