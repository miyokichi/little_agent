"""Profile paths flow from agent.json to live chat and served tasks."""
import io
import json
import sys
from dataclasses import replace

import pytest

from little_agent import agents
from little_agent.a2a.grant import WorkGrant
from little_agent.a2a.models import task_result_text
from little_agent.a2a.serve import build_service
from little_agent.cli import build_chat_context
from little_agent.control import StopController
from little_agent.factory import build_agent
from little_agent.mcp.manager import shutdown_shared
from little_agent.mcp.server import McpAgentServer, _CancelFlag
from little_agent.memory.store import NullMemoryStore
from test_agents import _config, write_profile
from test_skill_spec import make_skill


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "base"
    root.mkdir()
    config = _config(root, root / "agents", max_delegation_depth=0)
    directory = write_profile(config.agents_dir, "office", workspace="../../office-work", skill_dirs=["extra", "../../shared-skills"])
    make_skill(directory / "extra", name="local-document", description="Preferred local instructions.")
    make_skill(root / "shared-skills", name="local-document", description="Shared fallback.")
    make_skill(root / "shared-skills", name="shared-document")
    make_skill(directory / "skills", name="not-selected")
    return config, directory


def test_chat_switches_workspace_and_skill_roots_and_can_switch_back(project):
    config, directory = project
    office = agents.resolve_active(config, "office")
    ctx = build_chat_context(config, agents.default_profile(config), None, StopController("x"), NullMemoryStore())
    ctx.registry.dispatch(ctx, "/agent office")
    work = config.workspace / "office-work"
    assert ctx.agent.config.workspace == work
    assert work.is_dir()
    (work / "profile-local-file.txt").write_text("profile file", encoding="utf-8")
    assert "profile-local-file.txt" in ctx.session.send("list files")
    skills = {s.name: s.description for s in ctx.agent.skills.load_all()}
    assert set(skills) == {"local-document", "shared-document"}
    assert skills["local-document"] == "Preferred local instructions."
    displayed = ctx.registry.dispatch(ctx, "/config").output
    assert str(work) in displayed and str(directory / "extra") in displayed
    ctx.registry.dispatch(ctx, "/agent default")
    assert ctx.agent.config.workspace == config.workspace
    assert "profile-local-file.txt" not in ctx.session.send("list files")
    assert office.workspace == work


def test_explicit_skill_dirs_respect_name_filter_and_empty_list(project):
    config, directory = project
    write_profile(config.agents_dir, "subset", skill_dirs=[str(directory / "extra")], skills=["local_document"])
    write_profile(config.agents_dir, "none-selected", skill_dirs=[], skills=["datetime"])
    subset = agents.resolve_active(config, "subset")
    empty = agents.resolve_active(config, "none-selected")
    assert subset.enabled_skills() == ["local-document"]
    assert empty.skill_roots() == [] and empty.skill_names() == set()


@pytest.mark.parametrize("field,value", [("workspace", " "), ("workspace", []), ("skill_dirs", "skills"), ("skill_dirs", [42])])
def test_bad_directory_config_identifies_the_field(project, field, value):
    config, _ = project
    write_profile(config.agents_dir, "invalid", **{field: value})
    with pytest.raises(ValueError, match=field):
        agents.resolve_active(config, "invalid")


def test_a2a_and_mcp_use_profile_workspace_unless_a_grant_is_authorized(project):
    config, _ = project
    office = agents.resolve_active(config, "office")
    default_work = office.workspace
    case = default_work / "case"
    case.mkdir(parents=True)
    (default_work / "default-marker.txt").write_text("default", encoding="utf-8")
    (case / "granted-marker.txt").write_text("case", encoding="utf-8")
    unauthorized = config.workspace / "shared-skills"
    service = build_service(config, office, "127.0.0.1", 8801)
    server = McpAgentServer(config, office, io.StringIO())
    assert "local-document" in {skill["id"] for skill in service.card["skills"]}

    def a2a(workspace=None):
        grant = WorkGrant(workspace=workspace)
        return service.handle({"jsonrpc": "2.0", "id": 1, "method": "message/send", "params": {
            "message": {"role": "user", "messageId": "one", "parts": [{"kind": "text", "text": "list files"}],
                        "metadata": grant.to_metadata()},
        }})

    def mcp(workspace=None):
        return server._run_task({"instruction": "list files", "workspace": workspace}, _CancelFlag())

    assert "default-marker.txt" in task_result_text(a2a()["result"])
    assert "granted-marker.txt" in task_result_text(a2a(case)["result"])
    assert "error" in a2a(unauthorized)
    assert "default-marker.txt" in mcp()["content"][0]["text"]
    assert "granted-marker.txt" in mcp("case")["content"][0]["text"]
    assert mcp(str(unauthorized))["isError"]


def test_stdio_mcp_defaults_to_each_profile_workspace(project):
    config, _ = project
    settings = config.workspace / "mcp.json"
    settings.write_text(json.dumps({"mcpServers": {"fake": {"command": sys.executable}}}), encoding="utf-8")
    config = replace(config, mcp_config_paths=(settings,))
    for name in ("one", "two"):
        # Creating a view without selecting a server is enough to inspect its
        # manager's roots and process settings without spawning a subprocess.
        write_profile(config.agents_dir, name, workspace="work")
    try:
        one, two = [build_agent(config, agents.resolve_active(config, name), None, StopController("x"))
                    for name in ("one", "two")]
        for agent in (one, two):
            manager = agent.mcp.manager
            entry = manager.states["fake"].config
            assert manager._transport(entry).cwd == agent.config.workspace
            assert manager.roots == (agent.config.workspace,)
        assert one.mcp.manager is not two.mcp.manager
    finally:
        shutdown_shared()
