import importlib.util
from pathlib import Path

_PROMPT_SPEC = importlib.util.spec_from_file_location(
    "test_lead_agent_prompt_module",
    Path(__file__).parent.parent / "src/agents/lead_agent/prompt.py",
)
prompt_module = importlib.util.module_from_spec(_PROMPT_SPEC)
assert _PROMPT_SPEC and _PROMPT_SPEC.loader
_PROMPT_SPEC.loader.exec_module(prompt_module)


def test_prompt_requires_retrieval_before_writing_with_traceable_evidence(monkeypatch) -> None:
    monkeypatch.setattr(prompt_module, "_get_memory_context", lambda: "")
    monkeypatch.setattr(prompt_module, "get_skills_prompt_section", lambda: "")
    prompt = prompt_module.apply_prompt_template()

    assert "财政历史智能知识库" in prompt
    assert "Review injected `<task_memory_matches>` before any retrieval" in prompt
    assert "run ONE `book_search` routing pass" in prompt
    assert "dispatch subtasks via `write_todos` with assigned `doc_id`s" in prompt
    assert "After subtasks return, integrate ALL findings" in prompt
    assert "Copy exact numbered markers from tools/subtasks" in prompt
    assert "本表引文：" in prompt
    assert "Call `knowledge_checkpoint` after each substantive retrieval block" in prompt
    assert "Never fabricate URLs or use placeholder links" in prompt
    assert "present_file" not in prompt


def test_qa_mode_retains_parallel_historical_research(monkeypatch) -> None:
    monkeypatch.setattr(prompt_module, "_get_memory_context", lambda: "")
    monkeypatch.setattr(prompt_module, "get_skills_prompt_section", lambda: "")
    prompt = prompt_module.apply_prompt_template(subagent_enabled=True, qa_mode=True)

    assert "History / Fiscal-History Orchestration Pattern" in prompt
    assert "若已启用子代理且明显需要补充证据，可把检索拆成按 `任务目标 / 探索方向` 的并行子任务" in prompt
    assert "Mark independent todos `in_progress` together" in prompt
    assert "Cover multiple facets (periods, actors, institutions, mechanisms)" in prompt
    assert "Synthesize across books" in prompt
