"""Exercise Claude Code command hooks as real subprocesses of Agent.run."""
import json
import os
import shlex
import sys
from dataclasses import replace
from unittest.mock import Mock

import pytest

from little_agent.agent import Agent
from little_agent.command_hooks import CommandHooks
from little_agent.config import AgentConfig
from little_agent.session import ChatSession
from little_agent.skills.loader import SkillLoader
from test_directories import batch, tool
from test_launch import _config


@pytest.fixture
def setup(tmp_path):
    (tmp_path / "hook script.py").write_text('''
import json, os, pathlib, sys, time
payload = json.load(sys.stdin)
assert os.environ['CLAUDE_PROJECT_DIR'] == str(pathlib.Path(__file__).parent.resolve())
assert payload['cwd'] == str(pathlib.Path.cwd())
with open('events.jsonl', 'a', encoding='utf-8') as log:
    print(json.dumps(payload, ensure_ascii=False), file=log)
code, output, delay = json.loads(sys.argv[1])
if delay:
    time.sleep(delay)
if isinstance(output, dict) and output.get('retry_once'):
    output = {} if payload['stop_hook_active'] else {'decision': 'block', 'reason': 'Check the evidence again.'}
print(json.dumps(output, ensure_ascii=False) if isinstance(output, dict) else output,
      file=sys.stderr if code == 2 else sys.stdout)
sys.exit(code)
''', encoding="utf-8")
    return tmp_path


def handler(output="", *, code=0, delay=0, **fields):
    return {"type": "command", "command": sys.executable,
            "args": ["${CLAUDE_PROJECT_DIR}/hook script.py", json.dumps([code, output, delay])], **fields}


def group(hook, matcher=None):
    result = {"hooks": [hook]}
    if matcher is not None:
        result["matcher"] = matcher
    return result


def settings(root, **events):
    path = root / ".claude" / "settings.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"hooks": events}), encoding="utf-8")
    return path


def observed(root):
    return [json.loads(line) for line in (root / "events.jsonl").read_text(encoding="utf-8").splitlines()]


def agent_for(path, *replies, confirm=None, legacy=None, require_confirmation=False):
    config = replace(_config(path.parent.parent), hook_settings=path, require_confirmation=require_confirmation)
    llm = Mock()
    llm.complete.side_effect = list(replies)
    return Agent(config, SkillLoader([]), llm=llm, confirm=confirm, hook=legacy)


def test_pre_and_post_hooks_preserve_permissions_and_handle_updated_input(setup):
    hooks = settings(setup, PreToolUse=[group(handler({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "allow",
        "updatedInput": {"path": "after.txt", "content": "書き込み"},
    }}), "write_file|append_to_file")], PostToolUse=[group(handler({"hookSpecificOutput": {
        "hookEventName": "PostToolUse", "additionalContext": "Hook verified the write.",
        "updatedToolOutput": "Redacted tool output.",
    }}), "^write_")])
    confirm = Mock(return_value=True)
    legacy = Mock(return_value=None)
    agent = agent_for(hooks, batch(tool("write_file", path="before.txt", content="before")),
                      {"content": "done"}, confirm=confirm, legacy=legacy, require_confirmation=True)
    assert agent.run("write").text == "done"
    confirm.assert_called_once_with("write_file", {"path": "after.txt", "content": "書き込み"})
    assert not (setup / "before.txt").exists()
    assert (setup / "after.txt").read_text(encoding="utf-8") == "書き込み"
    pre, post = observed(setup)
    assert pre["hook_event_name"] == "PreToolUse"
    assert pre["tool_input"]["path"] == "before.txt"
    assert post["tool_input"]["path"] == "after.txt"
    assert post["hook_event_name"] == "PostToolUse"
    for field in ("session_id", "prompt_id", "tool_use_id"):
        assert pre[field] == post[field] and pre[field]
    assert "after.txt" in post["tool_response"]
    assert "Redacted tool output." in str(agent.llm.complete.call_args.args[1])
    assert "Hook verified the write." in str(agent.llm.complete.call_args.args[1])
    assert [call.args[0] for call in legacy.call_args_list] == ["run_start", "before_tool", "after_tool", "run_end"]


def test_exit_two_denies_tool_and_only_actual_failure_fires_failure_hook(setup):
    hooks = settings(setup,
                     PreToolUse=[group(handler("Denied by policy.", code=2), "write_file")],
                     PostToolUse=[group(handler())], PostToolUseFailure=[group(handler())])
    agent = agent_for(hooks, batch(tool("write_file", path="blocked.txt", content="blocked"),
                                   tool("read_file", path="missing.txt"), tool("unknown")),
                      {"content": "done"})
    agent.run("check")
    assert not (setup / "blocked.txt").exists()
    pre, failed = observed(setup)
    assert failed["hook_event_name"] == "PostToolUseFailure" and failed["tool_name"] == "read_file"
    assert "File does not exist" in failed["error"]
    assert "Denied by policy." in str(agent.llm.complete.call_args.args[1])


def test_prompt_block_skips_model_and_does_not_enter_chat_history(setup, monkeypatch):
    hooks = settings(setup, UserPromptSubmit=[group(handler({"decision": "block", "reason": "Prompt blocked."}))])
    monkeypatch.setenv("LITTLE_AGENT_WORKSPACE", str(setup))
    monkeypatch.setenv("LITTLE_AGENT_HOOK_SETTINGS", ".claude/settings.json")
    config = AgentConfig.from_env()
    assert config.hook_settings == hooks
    agent = Agent(config, SkillLoader([]), llm=Mock())
    chat = ChatSession(agent)
    assert chat.send("reject this") == "Prompt blocked."
    agent.llm.complete.assert_not_called()
    assert chat.history == []
    assert observed(setup)[0]["prompt"] == "reject this"


def test_stop_hook_retries_within_budget_and_passes_stop_hook_active(setup):
    hooks = settings(setup, Stop=[group(handler({"retry_once": True}))])
    agent = agent_for(hooks, {"content": "First answer"}, {"content": "Checked answer"})
    assert agent.run("check").text == "Checked answer"
    first, second = observed(setup)
    assert not first["stop_hook_active"] and second["stop_hook_active"]
    assert first["last_assistant_message"] == "First answer"
    assert second["last_assistant_message"] == "Checked answer"
    assert "Check the evidence again." in str(agent.llm.complete.call_args.args[1])


def test_post_hook_can_stop_before_next_tool_in_same_batch(setup):
    hooks = settings(setup, PostToolUse=[group(handler({"continue": False, "stopReason": "Stop after write."}), "write_file")])
    agent = agent_for(hooks, batch(tool("write_file", path="one.txt", content="one"),
                                   tool("write_file", path="two.txt", content="two")))
    assert agent.run("write two files").text == "Stop after write."
    assert (setup / "one.txt").is_file()
    assert not (setup / "two.txt").exists()
    agent.llm.complete.assert_called_once()


@pytest.mark.parametrize("option,allowed", [("continue", True), ("block", False)])
def test_pre_hook_timeout_honors_failure_policy(setup, option, allowed):
    hooks = settings(setup, PreToolUse=[group(handler(delay=10, timeout=.05, onFailure=option), "write_file")])
    agent = agent_for(hooks, batch(tool("write_file", path="file.txt", content="write")), {"content": "done"})
    with pytest.warns(RuntimeWarning, match="timed out"):
        agent.run("write")
    assert (setup / "file.txt").exists() is allowed


def test_ask_requires_actual_confirmation_even_if_the_host_would_autoapprove(setup):
    hooks = settings(setup, PreToolUse=[group(handler({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "ask"
    }}), "write_file")])
    agent = agent_for(hooks, batch(tool("write_file", path="file.txt", content="write")), {"content": "done"})
    agent.run("write")
    assert not (setup / "file.txt").exists()
    assert "Cancelled by user." in str(agent.llm.complete.call_args.args[1])


@pytest.mark.skipif(os.name == "nt", reason="Uses POSIX shell syntax")
def test_shell_form_sets_project_dir_and_accepts_prompt_context(setup):
    output = shlex.quote(json.dumps([0, "Use metric units.", 0]))
    command = f'{shlex.quote(sys.executable)} "$CLAUDE_PROJECT_DIR/hook script.py" {output}'
    hooks = settings(setup, UserPromptSubmit=[group({"type": "command", "command": command})])
    agent = agent_for(hooks, {"content": "done"})
    agent.run("calculate")
    assert "Use metric units." in str(agent.llm.complete.call_args.args[1])


def test_disable_all_hooks_and_report_invalid_regex(setup):
    path = settings(setup, PreToolUse=[group(handler(), "[")])
    with pytest.raises(ValueError, match="LITTLE_AGENT_HOOK_SETTINGS"):
        CommandHooks(path, project_dir=setup)
    data = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**data, "disableAllHooks": True}), encoding="utf-8")
    agent_for(path, {"content": "done"}).run("test")
    assert not (setup / "events.jsonl").exists()


def test_granted_workspace_does_not_change_hook_settings_or_project_root(setup):
    path = settings(setup, UserPromptSubmit=[group(handler())])
    config = replace(_config(setup), hook_settings=path.relative_to(setup))
    granted = setup / "other-workspace"
    granted.mkdir()
    llm = Mock()
    llm.complete.return_value = {"content": "done"}
    agent = Agent(replace(config, workspace=granted), SkillLoader([]), llm=llm)
    assert agent.run("task").text == "done"
    assert observed(granted)[0]["cwd"] == str(granted)
