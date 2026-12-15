from decimal import Decimal
from importlib import import_module
from json import dumps, loads

import httpx
from fastapi.testclient import TestClient

from src.gateway.fiscal_analysis import FiscalValue, compare_fiscal_values, verify_fiscal_total

gateway_app = import_module("src.gateway.app")
CHAT_PATH = "/internal/nexent/chat"


def test_nexent_research_stream_binds_conversation_to_site_user(monkeypatch):
    monkeypatch.setattr(gateway_app, "get_app_config", lambda: None)
    monkeypatch.setattr(gateway_app, "configure_persistent_error_logging", lambda: None)
    monkeypatch.setenv("HISTORY_NEXENT_PROXY_TOKEN", "site-secret")
    monkeypatch.setenv("HISTORY_NEXENT_BASE_URL", "https://nexent.example")
    monkeypatch.setenv("HISTORY_NEXENT_API_KEY", "agent-secret")
    monkeypatch.setenv("HISTORY_NEXENT_AGENT_NAME", "research-agent")
    monkeypatch.setenv("HISTORY_MCP_WEBSITE_ORIGIN", "https://history.example")
    monkeypatch.delenv("HISTORY_ASSET_BASE_URL", raising=False)
    monkeypatch.delenv("HISTORY_GRAPH_BASE_URL", raising=False)
    requests = []
    events = [
        {"type": "conversation_created", "content": {"conversation_id": 42}},
        {"type": "tool", "tool_name": "search_history_evidence", "content": ""},
        {"type": "final_answer", "content": "未确认", "answer_phase": "delta"},
        {"type": "model_attempt_control", "phase": "rollback", "content": ""},
        {
            "type": "search_content",
            "content": dumps([{"tool_sign": "q", "cite_index": 1, "url": "https://history.example/source", "title": "财政史"}]),
        },
        {"type": "final_answer", "content": "正文[[q1]]", "answer_phase": "delta"},
        {"type": "final_answer", "content": "", "answer_phase": "complete"},
    ]

    def handle(request):
        assert request.url.path == "/api/nb/v1/chat/run"
        assert request.headers["Authorization"] == "Bearer agent-secret"
        requests.append(loads(request.content))
        body = "".join(f"data: {dumps(event)}\n\n" for event in events)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body)

    app = gateway_app.create_app()
    with TestClient(app) as gateway:
        original_client = app.state.nexent_http
        app.state.nexent_http = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        headers = {"Authorization": "Bearer site-secret"}
        prompt = {"user_id": "member-one", "mode": "comparison", "message": "比较财政收入"}
        tools = gateway.post(
            "/internal/history-mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"Accept": "application/json, text/event-stream"},
        )
        assert tools.status_code == 200, tools.text
        assert {tool["name"] for tool in tools.json()["result"]["tools"]} == {
            "search_history_evidence",
            "calculate_fiscal_comparison",
            "verify_fiscal_table",
        }
        assert gateway.post(CHAT_PATH, json=prompt).status_code == 401
        first = gateway.post(CHAT_PATH, json=prompt, headers=headers)
        assert first.status_code == 200
        translated = [loads(line[6:]) for line in first.text.splitlines() if line.startswith("data: ")]
        assert [event["type"] for event in translated] == ["session", "tool", "answer", "answer", "references", "answer", "answer", "done"]
        assert translated[3]["reset"] is True
        assert translated[4]["citations"][0]["id"] == "q1"
        assert "history-fiscal-comparison" in requests[0]["query"]
        assert requests[0]["final_answer_mode"] == "delta"
        assert "conversation_id" not in requests[0]
        token = translated[0]["session"]

        continued = gateway.post(CHAT_PATH, json={**prompt, "session": token}, headers=headers)
        assert continued.status_code == 200
        assert requests[1]["conversation_id"] == 42
        forbidden = gateway.post(CHAT_PATH, json={**prompt, "session": token, "user_id": "member-two"}, headers=headers)
        assert forbidden.status_code == 400
        assert len(requests) == 2

        gateway.portal.call(app.state.nexent_http.aclose)
        app.state.nexent_http = original_client


def _reading(value, period, row, *, unit="元"):
    return FiscalValue.model_validate(
        {
            "label": row,
            "value": value,
            "measure": {
                "indicator": "财政收入",
                "unit": unit,
                "currency_system": "银元",
                "basis": "决算实收",
                "coverage": "中央政府",
                "period": period,
                "period_kind": "财政年度",
            },
            "source": {"evidence_id": "史料", "url": "https://history.example/source", "row": row, "column": period},
        }
    )


def test_fiscal_tools_preserve_inputs_and_report_incomparable_values():
    first = _reading("2.10", "1924", "财政收入")
    second = _reading("2.73", "1925", "财政收入")
    calculated = compare_fiscal_values(first, second, "growth_percent")
    assert calculated.result == Decimal("30.000000")
    assert calculated.inputs == [first, second]
    blocked = compare_fiscal_values(first, _reading("3.10", "1925", "财政收入", unit="千元"), "difference")
    assert blocked.status == "blocked"
    assert "单位不一致。" in blocked.issues


def test_fiscal_table_requires_disjoint_components_and_reconciles_decimal_sum():
    inputs = [_reading("0.10", "1925", "关税"), _reading("0.20", "1925", "盐税")]
    reported = _reading("0.31", "1925", "合计")
    mismatched = verify_fiscal_total(inputs, reported, Decimal(0), True)
    assert mismatched.status == "mismatch"
    assert mismatched.result == Decimal("0.30")
    assert mismatched.difference == Decimal("-0.01")
    assert verify_fiscal_total(inputs, reported, Decimal("0.01"), True).status == "matched"
    assert verify_fiscal_total(inputs, reported, Decimal(0), False).status == "blocked"
    assert verify_fiscal_total([inputs[0], inputs[0]], reported, Decimal(0), True).status == "blocked"
