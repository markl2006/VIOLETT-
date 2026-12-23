"""Offline checks for Windows model approval, wire compatibility and manager handoff."""

import sys
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from email.message import Message
from io import BytesIO, StringIO
from types import SimpleNamespace
from unittest.mock import patch

from test_lab_agent import CONFIG, SERVICE, Agent, request

with patch.object(sys, "path", [str(SERVICE), *sys.path]):
    import manager
    from lab_agent.contracts import Config, Fault, Settings, canonical_tag, decode, new_run
    from lab_agent.development import managed_loop
    from lab_agent.server import Handler

MODEL = "violett-adapter-1"
PIN = "a" * 64
PAIR = {"candidate_model": MODEL, "candidate_digest": PIN}
APPROVED = replace(CONFIG, **PAIR)
BASELINE = request(suite="phase_1_adapter")["settings"]


class ApprovalTests(unittest.TestCase):
    def test_persisted_approval_and_worker_round_trip(self):
        legacy = {"commit": CONFIG.commit, "model": CONFIG.model, "digest": CONFIG.digest}
        self.assertEqual(Config(**legacy).to_wire(), legacy)
        self.assertEqual(APPROVED.to_wire(), legacy | PAIR)
        self.assertEqual(Config(**APPROVED.to_wire()), APPROVED)
        self.assertEqual(canonical_tag(MODEL), MODEL + ":latest")
        self.assertEqual(canonical_tag(MODEL + ":v2"), MODEL + ":v2")
        for kwargs in (
            {"candidate_model": MODEL},
            {"candidate_digest": PIN},
            {"candidate_model": CONFIG.model, "candidate_digest": PIN},
            PAIR | {"candidate_digest": "A" * 64},
            PAIR | {"candidate_digest": "a" * 63},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(Fault):
                Config(**legacy, **kwargs)
        for name in ("", "a" * 129, "../model", "a b", "a:local", "b:CLOUD", "c-cloud", 1):
            with self.subTest(name=name), self.assertRaises(Fault):
                Config(**legacy, candidate_model=name, candidate_digest=PIN)

    def test_selection_binds_pins_and_preserves_legacy_settings(self):
        for approval in (CONFIG, APPROVED):
            for explicit in (
                {},
                {"candidate_model": CONFIG.model},
                {"candidate_model": CONFIG.model, "candidate_digest": CONFIG.digest},
            ):
                request_settings = Settings.parse(BASELINE | explicit, approval)
                self.assertEqual(request_settings.to_wire(), BASELINE)
                self.assertEqual(
                    approval.resolve_candidate(**explicit), (CONFIG.model, CONFIG.digest)
                )
        for explicit in ({"candidate_model": MODEL}, PAIR):
            settings = Settings.parse(BASELINE | explicit, APPROVED)
            self.assertEqual(settings.to_wire(), BASELINE | PAIR)
            self.assertEqual(Settings.parse(settings.to_wire(), APPROVED), settings)
            with self.assertRaises(Fault):
                Settings.parse(settings.to_wire(), replace(APPROVED, candidate_digest="b" * 64))
            with self.assertRaises(Fault):
                Settings.parse(settings.to_wire(), CONFIG)

    def test_client_cannot_register_or_override_a_candidate(self):
        for kwargs in (
            {"candidate_model": "other", "candidate_digest": PIN},
            {"candidate_model": CONFIG.model, "candidate_digest": PIN},
            {"candidate_digest": PIN},
            {"candidate_model": None},
            PAIR | {"candidate_digest": None},
            PAIR | {"candidate_digest": CONFIG.digest},
            PAIR | {"suite": "qualification"},
            PAIR | {"suite": "diagnostic"},
            PAIR | {"model": MODEL},
            {"approved_models": [PAIR]},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(Fault):
                Settings.parse(BASELINE | kwargs, APPROVED)

    def test_candidate_health_requires_both_headers_and_hides_legacy_latest(self):
        agent = Agent(":memory:", APPROVED)
        self.addCleanup(agent.close)
        token = agent.pair({"code": agent.begin_pair()})
        headers = Message()
        headers["Tailscale-User-Login"] = "fixture"
        headers["Authorization"] = "Bearer " + token
        req = SimpleNamespace(
            server=SimpleNamespace(agent=agent), headers=headers, path="/v1/health", command="GET"
        )
        latest = new_run("1" * 32, Settings.parse(BASELINE | PAIR, APPROVED), APPROVED)
        adapter, candidate = "X-Violett-Phase-1-Adapter", "X-Violett-Adapter-Candidate"
        with patch.object(agent, "_latest", return_value=latest):
            for field in (adapter, candidate):
                headers[field] = "1"
                status = Handler._dispatch(req)
                self.assertFalse(status.keys() & PAIR.keys())
                self.assertIsNone(status["latest"])
                del headers[field]
            headers[adapter] = headers[candidate] = "1"
            self.assertIsNone(Handler._dispatch(req)["latest"])
            headers["X-Violett-Adapter-Thinking"] = "1"
            status = Handler._dispatch(req)
            self.assertEqual(status["latest"], latest)
            self.assertEqual({k: status[k] for k in PAIR}, PAIR)
            headers[candidate] = "1"
            with self.assertRaises(Fault):
                Handler._dispatch(req)

    def test_full_health_requires_opt_in_and_hides_new_runs_from_older_clients(self):
        agent = Agent(":memory:", APPROVED)
        self.addCleanup(agent.close)
        headers = Message()
        headers["Tailscale-User-Login"] = "fixture"
        headers["Authorization"] = "Bearer " + agent.pair({"code": agent.begin_pair()})
        headers["X-Violett-Phase-1-Adapter"] = headers["X-Violett-Adapter-Candidate"] = "1"
        req = SimpleNamespace(
            server=SimpleNamespace(agent=agent), headers=headers, path="/v1/health", command="GET"
        )
        headers["X-Violett-Adapter-Thinking"] = "1"
        name = "phase_1_adapter_full"
        for options in (
            BASELINE | {"suite": name},
            BASELINE | {"configuration": "train_v3"},
            BASELINE | {"configuration": "train_v6"},
        ):
            latest = new_run("1" * 32, Settings.parse(options, APPROVED), APPROVED)
            with (
                patch.object(agent, "_latest", return_value=latest),
                patch(
                    "lab_agent.adapter_preflight.identity_status",
                    return_value="model_identity_mismatch",
                ) as probe,
            ):
                legacy = Handler._dispatch(req)
                self.assertNotIn(name, legacy["suites"])
                self.assertNotIn("adapter_identity", legacy)
                self.assertIsNone(legacy["latest"])
                headers["X-Violett-Adapter-Full"] = "1"
                self.assertEqual(Handler._dispatch(req), legacy)
                headers.replace_header("X-Violett-Adapter-Full", "2")
                status = Handler._dispatch(req)
                self.assertEqual(status["adapter_identity"], "busy")
                probe.assert_not_called()
                latest["status"] = "succeeded"
                status = Handler._dispatch(req)
                self.assertIn(name, status["suites"])
                self.assertEqual(status["latest"], latest)
                self.assertEqual(status["adapter_identity"], "model_identity_mismatch")
                probe.assert_called_once_with(APPROVED)
                del headers["X-Violett-Adapter-Full"]

    def test_private_manager_identity_preserves_candidate_on_upgrades(self):
        agent = Agent(":memory:", APPROVED)
        self.addCleanup(agent.close)
        agent.pair({"code": agent.begin_pair()})
        server = SimpleNamespace(agent=agent, serve_forever=lambda: None, shutdown=lambda: None)
        boot = {**manager.WIRE, "attempt": None}
        with (
            patch.object(sys, "stdin", SimpleNamespace(buffer=BytesIO())),
            redirect_stdout(StringIO()) as out,
        ):
            managed_loop(server, boot)
        frame = decode(out.getvalue().encode())
        identity = manager.agent_identity(frame, APPROVED.commit)
        self.assertEqual({k: identity[k] for k in PAIR}, PAIR)
        new_commit = "b" * 40
        self.assertEqual(
            manager.agent_identity(frame | {"commit": new_commit}, new_commit), identity
        )
        changed = frame | {"candidate_digest": "b" * 64}
        self.assertNotEqual(manager.agent_identity(changed, APPROVED.commit), identity)
        with self.assertRaises(manager.Failure):
            manager.agent_identity(frame | {"candidate_digest": None}, APPROVED.commit)
