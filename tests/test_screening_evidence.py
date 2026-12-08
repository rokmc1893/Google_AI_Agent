from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.agent_graph import LegalScreeningPipeline


def test_multiline_ip_clause():
    pipeline = object.__new__(LegalScreeningPipeline)
    text = "제1조 목적\n제2조 지식재산권\n결과물은 발주사에 귀속한다."
    issue, = pipeline._screen_issues_rules(text)
    assert issue["clause_text"] == "제2조 지식재산권\n결과물은 발주사에 귀속한다."


def test_unverified_quote():
    pipeline = object.__new__(LegalScreeningPipeline)
    pipeline.llm = SimpleNamespace(enabled=True, generate_json=Mock())
    response = {"issues": [{"clause_text": "없는 수치"}, {"clause_text": "검수한다."}]}
    pipeline.llm.generate_json.return_value = response
    state = {"contract_masked": "검수한다."}
    result = pipeline.screen_issues_node(state)
    assert result["unconfirmed_count"] == 1
    assert [item["clause_text"] for item in result["issues"]] == ["검수한다."]
    response["issues"].pop()
    with pytest.raises(ValueError, match="원문 인용"):
        pipeline.screen_issues_node(state)


def test_concurrent_demasking_isolates_job_values(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from backend import agent_graph

    barrier = Barrier(2)
    original = agent_graph.MaskingGuard.unmask

    def wait_before_unmask(guard, text):
        barrier.wait(timeout=3)
        return original(guard, text)

    monkeypatch.setattr(agent_graph.MaskingGuard, "unmask", wait_before_unmask)
    pipeline = LegalScreeningPipeline()
    states = [
        dict(masking_map={"[COMPANY_A]": company}, final_report="[COMPANY_A]", email_draft="[COMPANY_A]")
        for company in ("가상 회사 갑", "가상 회사 을")
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(pipeline.demask_results_node, states))

    assert [(r["output_report"], r["output_email"]) for r in results] == [
        ("가상 회사 갑", "가상 회사 갑"),
        ("가상 회사 을", "가상 회사 을"),
    ]


def test_law_search_only_uses_fixed_topics(monkeypatch):
    from backend.rag import retriever

    search = Mock(return_value=[])
    monkeypatch.setattr(retriever, "search_related_laws", search)
    monkeypatch.setattr(retriever, "get_rag_status", lambda: (False, "disabled", None))
    contract = "비공개 프로젝트 별똥별의 지체상금은 내부 기준에 따른다."
    retriever.build_law_context(contract)
    retriever.build_law_context(contract, [{"title": "별똥별 위약금", "description": "내부 기준"}])
    assert {call.args[0] for call in search.call_args_list} == {"납품 지연 지체상금", "채무불이행 위약금"}


def test_law_rag_queries_only_the_law_index(monkeypatch):
    from backend.rag import retriever

    search = Mock(return_value=[])
    monkeypatch.setattr(retriever, "search_similar_chunks", search)
    monkeypatch.setattr(retriever, "search_related_laws", Mock(return_value=[]))
    monkeypatch.setattr(retriever, "get_rag_status", lambda: (True, "ready", None))
    if hasattr(retriever, "add_document_chunks"):
        monkeypatch.setattr(retriever, "add_document_chunks", Mock())
    retriever.build_law_context("비공개 본문의 손해배상 한도를 확인한다.")
    search.assert_called_once_with("손해배상 책임 한도", top_k=2)
