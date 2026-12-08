import json
from datetime import date
from types import SimpleNamespace

import pytest

from backend import law_client
from backend.agent_graph import LegalScreeningPipeline
from backend.services.pipeline_service import map_state_to_screening_result


AS_OF = date(2026, 12, 8)
URL = "https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=284415&efYd=20260317"


def official_reply(**changes):
    body = {
        "법령명": "민법", "기준일": "20261208", "출처": URL,
        "조문_원문": {
            "조문": "제398조", "제목": "배상액의 예정", "시행일자": "20260317",
            "본문": "제398조(배상액의 예정)",
            "항": [{"항번호": "②", "내용": "② 테스트용 조문 원문."}],
        },
    }
    body.update(changes)
    return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(body)}]}}


def test_lookup_checks_source_and_article_metadata(monkeypatch):
    def post(url, *, json, **_):
        assert url == "https://www.law.go.kr/lawmcp"
        assert json["params"]["arguments"] == {"law_name": "민법", "no": 398, "date": "2026-12-08"}
        return SimpleNamespace(raise_for_status=lambda: None, json=official_reply)

    monkeypatch.setattr(law_client.httpx, "post", post)
    evidence = law_client.get_official_article("민법", 398, AS_OF)
    assert evidence["article"] == "제398조"
    assert evidence["effective_on"] == "2026-03-17"
    assert evidence["as_of"] == AS_OF.isoformat()
    assert "② 테스트용 조문 원문." in evidence["text"]
    assert evidence["url"] == URL


@pytest.mark.parametrize("change", [
    {"출처": "https://www.law.go.kr.example.org/fake"},
    {"기준일": "20261209"},
    {"조문_원문": {"조문": "제399조", "본문": "불일치", "시행일자": "20260317"}},
    {"조문_원문": {"조문": "제398조", "본문": "시행일 누락"}},
])
def test_lookup_rejects_unverified_evidence(monkeypatch, change):
    monkeypatch.setattr(law_client.httpx, "post", lambda *a, **kw: SimpleNamespace(
        raise_for_status=lambda: None, json=lambda: official_reply(**change)))
    assert law_client.get_official_article("민법", 398, AS_OF) is None


@pytest.mark.parametrize("available", [True, False])
def test_output_keeps_contract_quote_and_attaches_only_verified_law(monkeypatch, available):
    from backend import agent_graph

    evidence = {"law_name": "민법", "article": "제398조", "title": "배상액의 예정",
                "text": "검증된 문구", "effective_on": "2026-03-17", "as_of": "2026-12-08", "url": URL}
    monkeypatch.setattr(agent_graph, "get_official_article", lambda *args: evidence if available else None)
    pipeline = object.__new__(LegalScreeningPipeline)
    pipeline.llm = SimpleNamespace(enabled=False)
    clause = "제8조 납기 지연 시 위약금을 지급한다."
    state = {
        "contract_masked": clause,
        "issues": [{"title": "위약금 검토", "description": "금액 확인", "risk_level": "MEDIUM",
                    "clause_text": clause, "legal_reference": "가짜법 제99조"}],
        "retrieved_docs": [{"category": "가짜법", "clause": "제99조", "keywords": ["위약금"]}],
    }
    pipeline.verify_with_sources_node(state)
    pipeline.generate_report_and_email_node(state)
    result = map_state_to_screening_result("job", state)
    issue = result.verified_issues[0]
    assert issue.clause_text == clause
    assert issue.clause_anchor.heading == "제8조"
    assert "가짜법" not in state["final_report"]
    if available:
        assert issue.law_evidence.url == URL
        assert URL in state["final_report"]
        assert "2026-03-17" in state["final_report"]
    else:
        assert issue.law_evidence is None
        assert "법령 판단 보류" in state["final_report"]


def test_official_lookup_uses_heading_only_in_matching_clause(monkeypatch):
    from unittest.mock import Mock
    lookup = Mock(return_value=None)
    monkeypatch.setattr("backend.agent_graph.get_official_article", lookup)
    pipeline = object.__new__(LegalScreeningPipeline)
    body = "기한이 지났을 때 계약금의 10%를 지급한다."
    state = {
        "contract_masked": f"제8조 (지체상금)\n{body}\n제9조 (대금 지급)\n대금은 매월 정산한다.",
        "issues": [{"title": "대금", "description": "", "clause_text": "대금은 매월 정산한다."}],
    }
    pipeline.verify_with_sources_node(state)
    lookup.assert_not_called()
    state["issues"][0]["clause_text"] = body
    pipeline.verify_with_sources_node(state)
    lookup.assert_called_once()
    assert state["verified_issues"][0]["clause_anchor"] == {"heading": "제8조"}


@pytest.mark.parametrize("claim", ["가짜법 제999조 위반입니다.", "민법 398조에 따릅니다.", "민법상 감액할 수 있습니다.", "민법 **제398조**에 따릅니다."])
def test_discard_generated_legal_claim_in_report_and_email(monkeypatch, claim):
    from unittest.mock import Mock
    monkeypatch.setattr("backend.agent_graph.get_official_article", lambda *args: None)
    pipeline = object.__new__(LegalScreeningPipeline)
    pipeline.llm = SimpleNamespace(enabled=True, generate_json=Mock(return_value={
        "final_report": claim, "email_draft": claim,
    }))
    clause = "제8조 위약금을 지급한다."
    state = {"contract_masked": clause, "issues": [
        {"title": "가짜법 제999조 위반", "description": "위법입니다.", "risk_level": "MEDIUM", "clause_text": clause},
    ]}
    pipeline.verify_with_sources_node(state)
    pipeline.generate_report_and_email_node(state)
    assert "법령 판단 보류" in state["final_report"]
    for output in ("final_report", "email_draft"):
        assert claim not in state[output]
        assert "가짜법" not in state[output] and "위법" not in state[output]
