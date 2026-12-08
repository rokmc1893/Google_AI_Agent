import json
from unittest.mock import Mock

from fastapi.testclient import TestClient

from api import index
from modules.rag_retriever import LegalDocument


def test_review_does_not_accumulate_private_contracts(monkeypatch, tmp_path, sample_contract_text):
    path = tmp_path / "legal.json"
    historical = LegalDocument(
        "old-contract", "이전 계약서", "contract_clause", "이전 고객 계약 내용"
    )
    statute = LegalDocument("statute", "테스트 법령", "statute", "배상 책임 테스트 데이터")
    original_db = json.dumps([vars(historical), vars(statute)], ensure_ascii=False)
    path.write_text(original_db, encoding="utf-8")
    monkeypatch.setattr(index, "TEMP_DB_PATH", path)
    monkeypatch.setattr(index, "retriever_instance", None)
    embed = Mock(return_value=[0.1] * 384)
    monkeypatch.setattr(index, "get_embed_fn", lambda: embed)
    monkeypatch.setattr("modules.db_connector.PostgresDBConnector", lambda: Mock(is_active=Mock(return_value=False)))
    monkeypatch.setenv("LLM_MODE", "keyword")

    with TestClient(index.app) as client:
        response = client.post("/api/review", json={"text": sample_contract_text})
        assert response.status_code == 200, response.text
        assert response.json()["success"]
        assert client.get("/api/db").json() == [vars(statute)]

    assert path.read_text(encoding="utf-8") == original_db
    embed.assert_any_call(statute.text)
    assert all(historical.text not in call.args[0] for call in embed.call_args_list)


def test_postgres_retriever_excludes_private_contracts(monkeypatch):
    historical = LegalDocument("old-contract", "이전 계약서", "contract_clause", "이전 고객 계약 내용")
    statute = LegalDocument("statute", "테스트 법령", "statute", "배상 책임 테스트 데이터")
    db = Mock()
    db.is_active.return_value = True
    db.load_all_documents.return_value = [historical, statute]
    monkeypatch.setattr(index, "retriever_instance", None)
    monkeypatch.setattr("modules.db_connector.PostgresDBConnector", lambda: db)
    embed = Mock(return_value=[0.1] * 384)
    monkeypatch.setattr(index, "get_embed_fn", lambda: embed)

    index.get_retriever()

    embed.assert_called_once_with(statute.text)
    db.upsert_documents.assert_not_called()
