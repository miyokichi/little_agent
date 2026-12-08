from dataclasses import replace
from importlib import import_module
from unittest.mock import Mock

import pytest

from little_agent.agent import Agent
from little_agent.config import AgentConfig
from little_agent.hooks import load_hook
from little_agent.skills.loader import SkillLoader
from test_directories import Replies, batch, tool
from test_launch import _config


def test_hook_can_block_one_call_and_preserves_normal_confirmation(tmp_path):
    events = []

    def hook(event, payload):
        events.append((event, payload))
        if event == "before_tool":
            path = payload["arguments"].pop("path")
            if path == "blocked.txt":
                return "protected"

    config = replace(_config(tmp_path), require_confirmation=True)
    confirm = Mock(return_value=True)
    llm = Replies(batch(tool("write_file", path="blocked.txt", content="x"),
                        tool("write_file", path="ok.txt", content="ok")),
                  {"content": "finished"})
    llm.complete = Mock(wraps=llm.complete)
    agent = Agent(config, SkillLoader([]), llm=llm, confirm=confirm, hook=hook)
    assert agent.run("write").text == "finished"
    assert [event for event, _ in events] == [
        "run_start", "before_tool", "after_tool", "before_tool", "after_tool", "run_end"
    ]
    assert events[0][1] == {"instruction": "write"}
    assert events[2][1]["tool_call_id"] == "call_1"
    assert events[2][1]["output"] == "Blocked by hook: protected"
    replies = [m for m in llm.complete.call_args.args[1] if m.role == "tool"]
    assert replies[0].tool_call_id == "call_1"
    assert "Blocked by hook: protected" in replies[0].content
    assert events[4][1]["output"].startswith("OK:")
    assert events[-1][1] == {"text": "finished", "completed": True}
    confirm.assert_called_once_with("write_file", {"path": "ok.txt", "content": "ok"})
    assert not (tmp_path / "blocked.txt").exists()
    assert (tmp_path / "ok.txt").read_text() == "ok"


def test_hook_reports_cancelled_tool_and_incomplete_run(tmp_path):
    config = replace(_config(tmp_path), require_confirmation=True, max_tool_steps=1)
    hook = Mock(return_value=None)
    agent = Agent(config, SkillLoader([]), llm=Replies(batch(tool("write_file", path="no.txt", content="x"))),
                  confirm=lambda *_: False, hook=hook)
    result = agent.run("write")
    after_tool, run_end = hook.call_args_list[-2:]
    assert after_tool.args[0] == "after_tool"
    assert after_tool.args[1]["output"] == "Cancelled by user."
    assert run_end.args == ("run_end", {"text": result.text, "completed": False})
    assert not (tmp_path / "no.txt").exists()


def test_load_configured_hook(tmp_path, monkeypatch):
    (tmp_path / "sample_hook.py").write_text(
        "events = []\ndef watch(event, payload):\n    events.append(event)\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv("LITTLE_AGENT_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("LITTLE_AGENT_ENABLE_LOGGING", "false")
    monkeypatch.setenv("LITTLE_AGENT_HOOK", "sample_hook:watch")
    agent = Agent(AgentConfig.from_env(), SkillLoader([]), llm=Replies({"content": "ok"}))
    agent.run("hello")
    assert import_module("sample_hook").events == ["run_start", "run_end"]


@pytest.mark.parametrize("spec", ["missing_separator", "little_agent:missing", "sys:version"])
def test_invalid_hook_configuration_fails_explicitly(spec):
    with pytest.raises(ValueError, match="LITTLE_AGENT_HOOK"):
        load_hook(spec)
