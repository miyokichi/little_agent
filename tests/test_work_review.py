from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from little_agent.a2a.peers import PeerPool
from little_agent.agent import RunResult
from little_agent.agents import AgentProfile
from little_agent.commands import CommandContext, CommandRegistry
from little_agent.config import AgentConfig
from little_agent.control import StopController
from little_agent.factory import build_agent
from little_agent.llm import LocalRuleClient
from little_agent.session import ChatSession
from test_a2a import ServedAgent


class WorkModel:
    def __init__(self) -> None:
        self.review_inputs: list[dict] = []
        self.mode = "normal"
        self.read_skill_before_review = False

    def complete(self, model, messages, tools):
        text = messages[-1].content
        if self.read_skill_before_review:
            if str(text).startswith("$work-review"):
                return {"content": "", "tool_calls": [{
                    "id": "read-review-skill", "name": "read_skill", "arguments": {"name": "work-review"}
                }]}
            if messages[-1].tool_call_id == "read-review-skill":
                assert str(text).startswith("[read_skill]")
                text = next(message.content for message in reversed(messages) if message.role == "user")
        if str(text).startswith("$work-review"):
            data = json.loads(text.split("## Context (JSON, provided for this task only)\n", 1)[1])
            self.review_inputs.append(data)
            assert "## Active skills" in messages[0].content
            source = next(item for item in data["log"] if item["role"] == "tool")
            question = next(item for item in data["log"] if item["text"].endswith("ですか？"))
            answer = next(item for item in data["log"] if item["text"] == "うん、表3だけ。")
            finding = {
                "kind": "exception", "title": "ターゲット列の例外",
                "statement": "表3のターゲットは設計値。", "scope": "資料A Rev.7 表3",
                "reuse": "表3から判断に使う値を選ぶときに参照する。",
                "status": "ready", "pending_reason": None,
                "documents": [{
                    "source": "資料A.txt", "revision": "Rev.7", "location": "表3",
                    "log_ids": [source["id"]]
                }],
                "evidence": [
                    {"log_id": question["id"], "quote": question["text"]},
                    {"log_id": answer["id"], "quote": ("存在しない引用" if self.mode == "bad-quote"
                                                       else answer["text"])},
                ],
            }
            pending = {**finding, "kind": "question", "title": "表4について",
                       "statement": "表4の適用範囲は未確認。", "status": "hold",
                       "pending_reason": "表4の値の区分を確認する。"}
            if self.mode == "reference-only":
                finding["evidence"] = [{"log_id": answer["id"], "quote": answer["text"]}]
            return {"content": json.dumps({"findings": [finding, pending]}, ensure_ascii=False)}
        if text == "資料Aを見て":
            return {"content": "", "tool_calls": [{
                "id": "read-source", "name": "read_file", "arguments": {"path": "資料A.txt"}
            }]}
        if str(text).startswith("[read_file]"):
            return {"content": "資料A Rev.7の表3は設計値ですか？"}
        return {"content": "表3だけに適用します。"}


class WikiPeer:
    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.valid_receipt = True

    def run(self, instruction, context=None, output_schema=None) -> RunResult:
        self.requests.append(context)
        assert "finding_id" in instruction
        assert "review_id" in output_schema["properties"]
        receipt = {
            "review_id": context["review_id"] if self.valid_receipt else "wrong-id",
            "results": [{"finding_id": item["id"], "status": "registered",
                         "page": "wiki/target.md", "detail": "追記済み"}
                        for item in context["findings"]],
        }
        return RunResult(json.dumps(receipt, ensure_ascii=False), data=receipt)


class WorkReviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.workspace = Path(temp.name)
        (self.workspace / "資料A.txt").write_text("Rev.7 表3\nターゲット", encoding="utf-8")
        self.model = WorkModel()
        config = AgentConfig(model="local", openai_api_key=None, openai_base_url="https://api.openai.com/v1",
                             workspace=self.workspace, agents_dir=self.workspace / "agents",
                             enable_work_review=True, require_confirmation=False, enable_logging=False)
        profile = AgentProfile("worker", config.agents_dir / "worker", self.workspace / "skills",
                               core_tools=["read_file", "delegate_task"])
        self.agent = build_agent(config, profile, confirm=None, stop=StopController(config.stop_hotkey))
        self.agent.llm = self.model
        self.session = ChatSession(self.agent)
        self.registry = CommandRegistry(self.workspace / "commands", self.workspace / "user-commands")
        self.context = CommandContext(self.session, self.registry)
        self.session.send("資料Aを見て")
        self.session.send("うん、表3だけ。")

    def dispatch(self, text):
        return self.registry.dispatch(self.context, text).output

    def test_completed_work_sends_source_and_original_evidence_to_configured_a2a_profile(self):
        self.model.read_skill_before_review = True
        peer = WikiPeer()
        with ServedAgent(peer) as served, patch.dict("os.environ", {
            "LITTLE_AGENT_A2A_PEERS": f"LLM_wiki={served.base_url}",
        }), patch("little_agent.work_review.shared_pool", return_value=PeerPool(self.agent.config)):
            output = self.dispatch("/work-review 資料Aの例外")
            self.assertIn("保存。", output)
            key = re.search(r"[a-f0-9]{32}", output)[0]
            self.assertIn("wiki/target.md", output)
            self.assertIn("確認待ち 1件", output)
            snapshot = json.loads(self.dispatch(f"/work-review --show {key}"))
            self.assertEqual(snapshot["state"], "processed")
            self.assertEqual(snapshot["findings"][1]["status"], "hold")
            self.assertTrue(any(event.get("tool_call_id") == "read-source" for event in snapshot["log"]))
            self.assertIn("新しい作業ログがありません", self.dispatch("/work-review"))
        self.assertEqual(len(peer.requests), 1)
        received = peer.requests[0]["findings"]
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0]["documents"][0]["source"], "資料A.txt")
        self.assertEqual(received[0]["documents"][0]["revision"], "Rev.7")
        self.assertEqual(received[0]["documents"][0]["location"], "表3")
        self.assertEqual([cite["quote"] for cite in received[0]["evidence"]],
                         ["資料A Rev.7の表3は設計値ですか？", "うん、表3だけ。"])
        self.assertNotIn("log", peer.requests[0])
        self.assertEqual(self.model.review_inputs[0]["focus"], "資料Aの例外")
        self.assertEqual(len(self.session.history), 4)

    def test_invalid_receipt_can_be_retried_using_same_finding_id(self):
        peer = WikiPeer()
        peer.valid_receipt = False
        with ServedAgent(peer) as served, patch.dict("os.environ", {
            "LITTLE_AGENT_A2A_PEERS": f"LLM_wiki={served.base_url}",
        }), patch("little_agent.work_review.shared_pool", return_value=PeerPool(self.agent.config)):
            output = self.dispatch("/work-review")
            key = re.search(r"[a-f0-9]{32}", output)[0]
            self.assertIn(f"/work-review --retry {key}", output)
            self.assertEqual(json.loads(self.dispatch(f"/work-review --show {key}"))["state"], "pending")
            peer.valid_receipt = True
            self.assertIn("wiki/target.md", self.dispatch(f"/work-review --retry {key}"))
            self.assertIn("processed", self.dispatch(f"/work-review --retry {key}"))
        self.assertEqual(len(self.model.review_inputs), 1)
        self.assertEqual(len(peer.requests), 2)
        self.assertEqual(peer.requests[0], peer.requests[1])

    def test_wiki_failure_reports_peer_reason_and_keeps_review_pending(self):
        peer = WikiPeer()
        with ServedAgent(peer) as served, patch.dict("os.environ", {
            "LITTLE_AGENT_A2A_PEERS": f"LLM_wiki={served.base_url}",
        }), patch("little_agent.work_review.shared_pool", return_value=PeerPool(self.agent.config)), patch.object(
            peer, "run", side_effect=RuntimeError("Wiki workspace is read-only.")
        ):
            output = self.dispatch("/work-review")
            self.assertIn("Wiki workspace is read-only.", output)
            key = re.search(r"[a-f0-9]{32}", output)[0]
            self.assertIn(f"/work-review --retry {key}", output)
            snapshot = json.loads(self.dispatch(f"/work-review --show {key}"))
            self.assertEqual(snapshot["state"], "pending")
            self.assertIn("Wiki workspace is read-only.", snapshot["error"])

    def test_review_without_configured_llm_explains_how_to_enable_it(self):
        self.agent.llm = LocalRuleClient()
        output = self.dispatch("/work-review")
        self.assertIn("OPENAI_API_KEY を設定", output)
        self.assertNotIn("not valid JSON", output)
        self.assertFalse((self.workspace / ".little_agent" / "work-review.sqlite3").exists())

    def test_fake_citation_never_reaches_wiki_and_does_not_consume_work_log(self):
        self.model.mode = "bad-quote"
        with patch("little_agent.work_review.shared_pool") as pool:
            self.assertIn("cannot be verified", self.dispatch("/work-review"))
            self.assertIn("cannot be verified", self.dispatch("/work-review"))
            pool.assert_not_called()
        self.assertFalse((self.workspace / ".little_agent" / "work-review.sqlite3").exists())

    def test_reference_only_candidate_stays_local(self):
        # Model proposes the ready finding even though the sole evidence now
        # comes from a Wiki lookup. The hook should hold it.
        evidence = self.session.work_review.events
        answer = next(item for item in evidence if item["text"] == "うん、表3だけ。")
        answer.update(role="reference", tool="delegate_task")
        self.model.mode = "reference-only"
        with patch("little_agent.work_review.shared_pool") as pool:
            output = self.dispatch("/work-review")
            self.assertIn("登録候補 0件、確認待ち 2件", output)
            pool.assert_not_called()
