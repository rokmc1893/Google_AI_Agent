from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from api import index


CONTRACT = "제3조 (위약금) 수급사는 계약 불이행 시 계약금의 20%를 위약금으로 지급한다."
SCREENING = "1. 제3조: 위약금 20% - 위험도 높음"
REPORT = "[요약]\n위약금 조항 검토가 필요합니다.\n[권고사항]\n- 위약금 산정 기준을 확인하세요."


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "mock-openai-key")
    monkeypatch.setenv("LLM_MODE", "openai")
    monkeypatch.setattr(index, "get_retriever", lambda: Mock(retrieve=Mock(return_value=[])))
    return TestClient(index.app)


def install_llms(monkeypatch, openai_responses, ollama_responses):
    openai = Mock()
    openai.invoke.side_effect = openai_responses
    ollama = Mock()
    ollama.invoke.side_effect = ollama_responses

    def make_llm(**options):
        return ollama if options.get("api_key") == "ollama" else openai

    monkeypatch.setattr("langchain_openai.ChatOpenAI", make_llm)
    return openai, ollama


def request_review(client):
    response = client.post("/api/review", json={"text": CONTRACT})
    assert response.status_code == 200, response.text
    assert response.json()["success"]
    return response.json()["report"]


def test_openai_screening_failure_switches_to_ollama(client, monkeypatch):
    openai, ollama = install_llms(
        monkeypatch, [RuntimeError("429 quota")],
        [SimpleNamespace(content=SCREENING), SimpleNamespace(content=REPORT)],
    )
    report = request_review(client)
    assert openai.invoke.call_count == 1
    assert ollama.invoke.call_count == 2
    assert "산정 기준" in report["recommendations"][0]
    assert report["overall_risk"] == "HIGH"


def test_openai_reporting_failure_switches_to_ollama(client, monkeypatch):
    openai, ollama = install_llms(
        monkeypatch, [SimpleNamespace(content=SCREENING), RuntimeError("429 quota")],
        [SimpleNamespace(content=REPORT)],
    )
    report = request_review(client)
    assert openai.invoke.call_count == 2
    assert ollama.invoke.call_count == 1
    assert "산정 기준" in report["recommendations"][0]


def test_both_models_fail_then_use_keyword_screening(client, monkeypatch):
    _, ollama = install_llms(monkeypatch, [RuntimeError("429 quota")], [RuntimeError("connection refused")])
    report = request_review(client)
    assert ollama.invoke.call_count == 1
    assert "로컬 키워드 매칭 폴백 모드" in report["summary"]
    assert any(item["article_ref"] == "제3조" for item in report["screening_results"])


def test_keyword_mode_does_not_call_models(client, monkeypatch):
    monkeypatch.setenv("LLM_MODE", "keyword")
    openai, ollama = install_llms(monkeypatch, [], [])
    report = request_review(client)
    assert "로컬 키워드 매칭 폴백 모드" in report["summary"]
    openai.invoke.assert_not_called()
    ollama.invoke.assert_not_called()


def test_keyword_mode_detects_contract_topic_in_article_title(client, monkeypatch):
    monkeypatch.setenv("LLM_MODE", "keyword")
    response = client.post(
        "/api/review",
        json={"text": "제3조 (경업금지) 계약 종료일부터 24개월 동안 동일한 서비스를 제공할 수 없다."},
    )
    assert response.status_code == 200, response.text
    actual = response.json()["report"]["screening_results"]
    assert [(issue["article_ref"], issue["risk_level"]) for issue in actual] == [("제3조", "MEDIUM")]


def test_keyword_mode_uses_local_embeddings_even_with_openai_key(monkeypatch):
    remote_embeddings = Mock()
    monkeypatch.setattr("langchain_openai.OpenAIEmbeddings", remote_embeddings)
    monkeypatch.setattr(index._embedding_cache, "get", lambda *_: None)
    monkeypatch.setattr(index._embedding_cache, "set", lambda *_: None)
    monkeypatch.setenv("OPENAI_API_KEY", "mock-openai-key")
    monkeypatch.setenv("LLM_MODE", "keyword")

    assert len(index.get_embed_fn()("검수")) == 384
    remote_embeddings.assert_not_called()
