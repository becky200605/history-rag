from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from subprocess import CompletedProcess
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "nexent-local.py"
spec = spec_from_file_location("nexent_local", SCRIPT)
nexent_local = module_from_spec(spec)
spec.loader.exec_module(nexent_local)


def test_status_reports_failing_login_and_logs_without_hiding_other_checks(
    monkeypatch, capsys
):
    def check_http(url, _timeout):
        if url.endswith("/auth"):
            raise RuntimeError("HTTP 502")

    def no_delay(probe, _seconds):
        probe(1)

    monkeypatch.setattr(nexent_local, "check_http", check_http)
    monkeypatch.setattr(nexent_local, "check_mysql", lambda timeout: None)
    monkeypatch.setattr(nexent_local, "check_mcp", lambda timeout: None)
    monkeypatch.setattr(nexent_local, "wait_for", no_delay)

    assert not nexent_local.check_services(1)
    output = capsys.readouterr()
    assert "[未就绪] 网站登录页 · HTTP 502" in output.err
    assert "logs --tail=80 frontend nginx" in output.err
    assert "[就绪] MySQL" in output.out
    assert "[就绪] 财政史 Gateway" in output.out
    assert "[就绪] 财政史 MCP" in output.out
    assert "[就绪] Nexent API" in output.out


def test_mcp_check_rejects_missing_required_tool(monkeypatch):
    monkeypatch.setattr(
        nexent_local.subprocess,
        "run",
        lambda *args, **kwargs: CompletedProcess(
            args, 0, '["search_history_evidence", "calculate_fiscal_comparison"]'
        ),
    )
    with pytest.raises(RuntimeError, match="verify_fiscal_table"):
        nexent_local.check_mcp(1)


def test_status_lists_missing_configuration_without_printing_values(
    tmp_path, monkeypatch, capsys
):
    env_file = tmp_path / "history.env"
    env_file.write_text(
        "QDRANT_MODE=server\nQDRANT_URL=https://example.invalid/value\n"
    )
    monkeypatch.delenv("HISTORY_NEXENT_MODEL_API_KEY", raising=False)
    nexent_local.report_configuration(
        env_file, SimpleNamespace(model=None, model_base_url=None)
    )
    output = capsys.readouterr().out
    assert "[待配置] 聊天模型" in output
    assert "[待配置] 腾讯云 Qdrant · 缺少 OPENAI_API_KEY" in output
    assert "example.invalid" not in output


def test_wait_for_keeps_last_probe_error(monkeypatch):
    times = iter((0, 0, 1, 1))
    monkeypatch.setattr(nexent_local.time, "monotonic", lambda: next(times))
    monkeypatch.setattr(nexent_local.time, "sleep", lambda delay: None)

    def probe(_timeout):
        raise RuntimeError("HTTP 503")

    with pytest.raises(RuntimeError, match="等待就绪超过 1 秒（HTTP 503）"):
        nexent_local.wait_for(probe, 1)
