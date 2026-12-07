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
