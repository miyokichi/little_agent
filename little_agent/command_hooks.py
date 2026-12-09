"""The synchronous command subset of Claude Code's JSON hook protocol."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


_TOOL_EVENTS = {"PreToolUse", "PostToolUse", "PostToolUseFailure"}
_EVENTS = _TOOL_EVENTS | {"UserPromptSubmit", "Stop"}
_MAX_MESSAGE = 10_000


@dataclass(slots=True)
class HookOutcome:
    block_reason: str | None = None
    stop_reason: str | None = None
    ask: bool = False
    updated_input: dict[str, Any] | None = None
    updated_output: str | None = None
    context: list[str] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class _CommandHook:
    command: str
    args: tuple[str, ...] | None
    shell: str | None
    timeout: float
    block_on_failure: bool
    matcher: re.Pattern[str] | None

    def run(self, payload: dict[str, Any], cwd: Path, project_dir: Path) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "CLAUDE_PROJECT_DIR": str(project_dir)}
        if self.args is not None:
            def expand_project(value: str) -> str:
                return re.sub(r"\$\{CLAUDE_PROJECT_DIR\}|\$CLAUDE_PROJECT_DIR\b", lambda _: str(project_dir), value)

            argv = [expand_project(value) for value in (self.command, *self.args)]
        elif self.shell == "powershell" or (self.shell is None and os.name == "nt" and not shutil.which("bash")):
            shell = shutil.which("pwsh") or shutil.which("powershell") or "powershell"
            argv = [shell, "-NoProfile", "-NonInteractive", "-Command", self.command]
        else:
            argv = ["bash" if os.name == "nt" else "/bin/sh", "-c", self.command]
        return subprocess.run(
            argv, cwd=cwd, env=env, input=json.dumps(payload, ensure_ascii=False),
            capture_output=True, encoding="utf-8", errors="replace", timeout=self.timeout, check=False,
        )


def _compile_matcher(value: Any) -> re.Pattern[str] | None:
    if value is None or value in ("*", ""):
        return None
    if not isinstance(value, str):
        raise ValueError("matcher must be a string")
    if re.fullmatch(r"[\w ,|\-]+", value):
        names = [re.escape(name.strip()) for name in re.split(r"[,|]", value) if name.strip()]
        if not names:
            raise ValueError("matcher must name a tool or be '*'")
        return re.compile(r"\A(?:" + "|".join(names) + r")\Z")
    return re.compile(value)


def _read_handlers(event: str, groups: Any) -> tuple[_CommandHook, ...]:
    if not isinstance(groups, list):
        raise ValueError(f"{event} must contain a list of matcher groups")
    handlers = []
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
            raise ValueError(f"{event} matcher group must have a hooks list")
        matcher = _compile_matcher(group.get("matcher")) if event in _TOOL_EVENTS else None
        for handler in group["hooks"]:
            if not isinstance(handler, dict) or handler.get("type") != "command":
                raise ValueError(f"{event} supports only type 'command'")
            if handler.get("async") or handler.get("asyncRewake") or "if" in handler:
                raise ValueError(f"{event} does not support async hooks or 'if' permission rules")
            command = handler.get("command")
            args = handler.get("args")
            shell = handler.get("shell")
            timeout = handler.get("timeout", 30 if event == "UserPromptSubmit" else 600)
            failure = handler.get("onFailure", "continue")
            if not isinstance(command, str) or not command.strip():
                raise ValueError(f"{event} command must be a nonempty string")
            if "args" in handler and (not isinstance(args, list) or not all(isinstance(arg, str) for arg in args)):
                raise ValueError(f"{event} args must be a list of strings")
            if shell not in (None, "bash", "powershell"):
                raise ValueError(f"{event} shell must be 'bash' or 'powershell'")
            if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
                raise ValueError(f"{event} timeout must be a positive number of seconds")
            if failure not in ("continue", "block"):
                raise ValueError(f"{event} onFailure must be 'continue' or 'block'")
            handlers.append(_CommandHook(command, None if args is None else tuple(args),
                                         shell, timeout, failure == "block", matcher))
    return tuple(handlers)


class CommandHooks:
    def __init__(self, filename: Path, *, project_dir: Path) -> None:
        self.project_dir = project_dir
        try:
            settings = json.loads(filename.read_text(encoding="utf-8-sig"))
            if not isinstance(settings, dict):
                raise ValueError("settings must be a JSON object")
            hooks = settings.get("hooks", {})
            if not isinstance(hooks, dict):
                raise ValueError("hooks must be a JSON object keyed by event")
            self.handlers = {} if settings.get("disableAllHooks") is True else {
                event: _read_handlers(event, groups) for event, groups in hooks.items() if event in _EVENTS
            }
        except (OSError, ValueError, OverflowError, re.error) as exc:
            raise ValueError(f"Cannot load LITTLE_AGENT_HOOK_SETTINGS {filename}: {exc}") from exc

    def emit(self, event: str, payload: dict[str, Any], cwd: Path) -> HookOutcome:
        result = HookOutcome()
        input_data = {**payload, "hook_event_name": event, "cwd": str(cwd)}
        seen = set()
        for hook in self.handlers.get(event, ()):
            if hook.matcher is not None and not hook.matcher.search(payload["tool_name"]):
                continue
            key = (hook.command, hook.args, hook.shell)
            if key in seen:
                continue
            seen.add(key)
            try:
                completed = hook.run(input_data, cwd, self.project_dir)
                stderr = completed.stderr.strip()[:_MAX_MESSAGE]
                if completed.returncode == 2:
                    _apply_block(event, result, stderr or f"{event} hook exited with status 2.")
                elif completed.returncode:
                    raise RuntimeError(f"exit status {completed.returncode}" + (f": {stderr}" if stderr else ""))
                else:
                    _apply_output(event, result, completed.stdout.strip())
            except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
                detail = f"timed out after {hook.timeout:g} seconds" if isinstance(exc, subprocess.TimeoutExpired) else str(exc)
                message = f"{event} hook failed: {detail}"
                warnings.warn(message, RuntimeWarning, stacklevel=2)
                if hook.block_on_failure:
                    _apply_block(event, result, message)
        return result


def _apply_block(event: str, result: HookOutcome, reason: str) -> None:
    if event in {"PreToolUse", "UserPromptSubmit", "Stop"}:
        if result.block_reason is None:
            result.block_reason = reason
    else:
        result.context.append(reason)


def _apply_output(event: str, result: HookOutcome, output: str) -> None:
    if not output.startswith("{"):
        if event == "UserPromptSubmit" and output:
            result.context.append(output[:_MAX_MESSAGE])
        return
    data = json.loads(output)
    details = data.get("hookSpecificOutput", {})
    if not isinstance(details, dict) or (details and details.get("hookEventName") != event):
        raise ValueError(f"hookSpecificOutput.hookEventName must be {event}")
    decision = details.get("permissionDecision") if event == "PreToolUse" else None
    if decision not in (None, "allow", "deny", "ask"):
        raise ValueError("supported permissionDecision values are allow, deny and ask")
    if event == "PreToolUse" and "updatedInput" in details and not isinstance(details["updatedInput"], dict):
        raise ValueError("updatedInput must be an object")
    if event == "PostToolUse" and "updatedToolOutput" in details and not isinstance(details["updatedToolOutput"], str):
        raise ValueError("updatedToolOutput must be a string for little_agent tools")
    if data.get("continue") is False and result.stop_reason is None:
        result.stop_reason = _message(data.get("stopReason")) or f"Stopped by {event} hook."
    notice = _message(data.get("systemMessage"))
    if notice:
        result.notices.append(notice)
    context = _message(details.get("additionalContext"))
    if context:
        result.context.append(context)
    reason = _message(data.get("reason"))
    if decision == "deny" or (decision is None and data.get("decision") == "block"):
        reason = _message(details.get("permissionDecisionReason")) or reason
        _apply_block(event, result, reason or f"Blocked by {event} hook.")
    if decision == "ask":
        result.ask = True
        reason = _message(details.get("permissionDecisionReason"))
        if reason:
            result.notices.append(reason)
    if event == "PreToolUse" and "updatedInput" in details:
        result.updated_input = details["updatedInput"]
    if event == "PostToolUse" and "updatedToolOutput" in details:
        result.updated_output = details["updatedToolOutput"]


def _message(value: Any) -> str:
    return value.strip()[:_MAX_MESSAGE] if isinstance(value, str) else ""
