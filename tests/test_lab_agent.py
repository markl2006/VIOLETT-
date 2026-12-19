"""Loopback contract and journal tests. No actual machine, model or tailnet traffic."""

import asyncio
import concurrent.futures
import http.client
import json
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from test_diagnostics import DIGEST, Comparison, ram

from benchmarks.lab_trace import capture
from benchmarks.qualification import qualify

SERVICE = Path(__file__).resolve().parents[1] / "services/lab-agent"
with patch.object(sys, "path", [str(SERVICE), *sys.path]):
    from lab_agent import Agent, Config, Server
    from lab_agent.contracts import Fault
    from lab_agent.management import Management

CONFIG = Config("a" * 40, "d" * 64)
DIAGNOSTIC = {
    "scope": "live",
    "platform": "win32",
    "ok": True,
    "checks": {
        "model": {
            "tag": CONFIG.model,
            "digest": CONFIG.digest,
            "context": 8192,
            "thinking": False,
            "quantization": "Q4_K_M",
        }
    },
}
ID = "1" * 32
ROUTE = "/v1/runs/" + ID


def request(name=ID, **changes):
    settings = {
        "suite": "diagnostic",
        "model": CONFIG.model,
        "context": 8192,
        "configuration": "baseline",
        "seed": 313,
        "repeats": 1,
    }
    return {"id": name, "settings": {**settings, **changes}}


class MixedPerformance(Comparison):
    """Four output limits and four unsupported answers across seven arms."""

    def __init__(self):
        super().__init__()
        self.remaining = {"AZURE": 4, "flight": 4}

    def handle(self, request):
        self.fault = ""
        if request.url.path == "/api/chat":
            question = json.loads(request.content)["messages"][-1]["content"]
            for marker in self.remaining:
                if self.remaining[marker] and marker in question:
                    self.remaining[marker] -= 1
                    self.fault = "quality"
        return super().handle(request)


class AgentTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = root / "lab.sqlite3"
        self.calls = []
        self.ready = threading.Event()
        self.paused = False
        self.agent = Agent(self.db, CONFIG, self.runner)
        self.server = Server(self.agent, port=0)
        self.listener = threading.Thread(target=self.server.serve_forever, args=(0.02,))
        self.listener.start()
        self.token = self.agent.pair({"code": self.agent.begin_pair()})

    def tearDown(self):
        self.server.shutdown()
        self.listener.join()
        self.server.server_close()
        self.agent.close()

    def runner(self, config, settings, emit, stop):
        self.calls.append(settings)
        emit("environment_validated", {"version": "0.40.22"})
        self.ready.set()
        if self.paused:
            stop.wait(5)
        return DIAGNOSTIC

    def api(self, route, body=None, expected=200, token=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        try:
            fields = {
                "Tailscale-User-Login": "test",
                "Content-Type": "application/json",
                "Authorization": "Bearer " + (self.token if token is None else token),
            }
            method = "GET" if body is None else "POST"
            if isinstance(body, dict):
                body = json.dumps(body).encode()
            connection.request(method, "/v1/" + route, body, {**fields, **headers})
            response = connection.getresponse()
            payload = json.loads(response.read())
            self.assertEqual(response.status, expected, payload)
            self.assertEqual(payload["v"], 1)
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            return payload
        finally:
            connection.close()

    def wait(self, timeout=5):
        self.agent.worker.join(timeout)
        self.assertFalse(self.agent.worker.is_alive())

    def test_auth_required_for_every_action_and_private_serve_only(self):
        for path, data in [
            ("health", None),
            ("runs", request()),
            ("handshake", {}),
            ("updates/approve", {}),
            ("updates/restart", {}),
            (f"runs/{ID}/events?after=0", None),
            (f"runs/{ID}/cancel", {}),
            (f"runs/{ID}/result", None),
        ]:
            self.api(path, data, 401, token="0" * 64)
            self.api(path, data, 401, Authorization="")
        self.api("health", expected=403, Origin="https://untrusted.invalid")
        self.api("health", expected=403, **{"Tailscale-User-Login": ""})
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        self.assertEqual(self.api("health")["model"], CONFIG.model)
        self.assertEqual(self.calls, [])

    def manage(self, phase="available", minimum="0.3.0"):
        self.frames = []
        offer = {"id": "b" * 64, "min_mac": minimum} if phase == "available" else None
        self.boot = {
            "version": "1.0.0",
            "supervisor_version": "1.0.0",
            "min_mac": "0.3.0",
            "status": {"phase": phase, "reason": None, "offer": offer},
        }
        self.control = Management(self.agent, self.boot, self.frames.append)
        self.assertNotIn("supervisor", self.api("health"))
        view = self.api("health", **{"X-Violett-Supervisor": "1"})
        self.proof = {**self.control.identity, "mac": "0.3.0"}
        self.assertEqual(view["supervisor"]["challenge"], self.proof["challenge"])
        self.approval = {**self.proof, "id": "b" * 64, "latest": None}

    def test_update_bound_to_boot_mac_release_and_closed_request(self):
        self.api("updates/approve", {}, 404)
        self.manage()
        self.api("runs", request(), 409)
        self.api("updates/approve", self.approval, 409)
        for key, value in (
            ("version", "1.0.1"),
            ("challenge", "a" * 32),
            ("commit", "f" * 40),
            ("protocol", True),
            ("mac", "0.2.0"),
        ):
            self.api("handshake", {**self.proof, key: value}, 409)
        self.assertFalse(self.frames)
        self.assertEqual(self.api("handshake", self.proof), {"v": 1, **self.proof})
        for key in ("url", "command", "sha", "ref", "branch", "key", "path"):
            self.api("updates/approve", {**self.approval, key: "untrusted"}, 400)
        self.api("updates/approve", {**self.approval, "id": "d" * 64}, 409)
        self.api("updates/approve", {**self.approval, "mac": "0.3.1"}, 409)
        self.api("updates/approve", self.approval)
        self.api("updates/approve", self.approval, 409)
        self.control.update(self.boot["status"])  # delayed discovery cannot reopen the gate
        self.assertEqual(self.control.health()["phase"], "installing")
        self.api("runs", request(), 409)
        self.assertEqual(
            self.frames,
            [
                {"event": "handshake", **self.proof},
                {"event": "approve", "id": "b" * 64, "mac": "0.3.0"},
            ],
        )
        self.control.update(self.boot["status"], reset=True)
        self.api("updates/approve", self.approval, 409)
        self.api("handshake", {**self.control.identity, "mac": "0.3.0"})
        self.api("runs", request())
        self.wait()

    def test_paired_mac_restart_holds_scheduler_until_new_handshake_or_timeout(self):
        self.manage()
        body = {**self.proof, "target": "0.5.0", "latest": None}
        self.api("updates/restart", body, 409)
        self.api("handshake", self.proof)
        self.api("updates/restart", {**body, "command": "no"}, 400)
        self.api("updates/restart", {**body, "target": "0.3.0"}, 409)
        self.api("updates/restart", {**body, "challenge": "f" * 32}, 409)
        self.api("updates/restart", {**body, "latest": ID}, 409)
        reply = self.api("updates/restart", body)
        self.assertEqual(reply, {"v": 1, "target": "0.5.0", "challenge": self.proof["challenge"]})
        self.api("handshake", self.proof)
        self.api("updates/restart", body, 409)
        self.api("updates/approve", self.approval, 409)
        self.api("runs", request(), 409)
        self.api("handshake", {**self.proof, "mac": "0.5.0"})
        self.assertTrue(self.control.can_run())
        self.api("updates/restart", {**body, "mac": "0.5.0", "target": "0.6.0"})
        self.assertFalse(self.control.can_run())
        with patch("lab_agent.management.time.monotonic", return_value=float("inf")):
            self.assertTrue(self.control.can_run())

    def test_active_or_intervening_run_prevents_install(self):
        self.manage()
        self.api("handshake", self.proof)
        self.paused = True
        self.api("runs", request())
        self.assertTrue(self.ready.wait(2))
        approval = {**self.approval, "latest": ID}
        self.api("updates/approve", approval, 409)
        self.api(ROUTE[4:] + "/cancel", {})
        self.wait()
        self.api("updates/approve", self.approval, 409)
        self.api("updates/approve", approval)

    def test_trial_requires_a_fresh_handshake_before_admitting_work(self):
        self.manage(minimum="0.4.0")
        self.api("handshake", self.proof)
        self.assertEqual(self.control.health()["phase"], "incompatible")
        self.api("updates/approve", self.approval, 409)
        old = self.proof
        self.manage("verifying")
        self.api("handshake", old, 409)
        self.api("handshake", self.proof)
        self.api("runs", request(), 409)
        self.control.update({"phase": "idle", "reason": None, "offer": None})
        self.api("runs", request())
        self.wait()

    def test_single_use_expiry_lockout_hash_only_and_owner_isolation(self):
        self.api("runs", request())
        self.wait()
        with AgentContext(self.db) as agent:
            self.server.agent = agent
            self.assertEqual(self.api("health")["latest"]["id"], ID)
            agent.revoke()
            self.api("health", expected=401)
            expired = agent.begin_pair()
            agent.expires = 0
            self.api("pair", {"code": expired}, 401)
            locked = agent.begin_pair()
            for _ in range(5):
                self.api("pair", {"code": "invalid"}, 401)
            self.api("pair", {"code": locked}, 401)
            code = agent.begin_pair()
            self.token = self.api("pair", {"code": code})["token"]
            self.api("pair", {"code": code}, 401)
            self.assertIsNone(self.api("health")["latest"])
            self.api(f"runs/{ID}/result", expected=404)
            self.api(f"runs/{ID}/events?after=0", expected=404)
            self.api(f"runs/{ID}/cancel", {}, 404)
            self.api("runs", request(), 409)
            self.assertNotIn(self.token.encode(), self.db.read_bytes())
            self.assertNotIn(code.encode(), self.db.read_bytes())

    def test_contract_rejects_paths_commands_duplicate_keys_and_resource_excess(self):
        for key, value in [
            ("suite", "run"),
            ("model", "cloud"),
            ("context", 32768),
            ("context", 8192.0),
            ("seed", True),
            ("seed", -1),
            ("seed", 2**31),
            ("repeats", 6),
            ("repeats", 0),
            ("repeats", 1.0),
            ("configuration", "other"),
            ("command", "whoami"),
            ("checkout", "../"),
            ("url", "http://127.0.0.1/"),
            ("repeats", 2),
        ]:
            with self.subTest(key=key, value=value):
                self.api("runs", request(**{key: value}), 400)
        self.api("runs", request("../"), 400)
        self.api("runs", request() | {"shell": "whoami"}, 400)
        self.api("runs", b'{"id":1,"id":2}', 400)
        self.api("runs", b"\xff", 400)
        self.api("runs", b"x" * 4097, 413)
        self.api("runs", request(), 400, **{"Content-Type": "text/plain"})
        self.api("runs/../result", expected=404)
        self.api("runs", request(suite="qualification"), 409)
        self.assertEqual(self.calls, [])

    def test_simultaneous_duplicates_disconnect_resume_and_cancel(self):
        self.paused = True
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            runs = list(pool.map(lambda _: self.api("runs", request())["run"], range(6)))
        self.assertTrue(self.ready.wait(2))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual({run["id"] for run in runs}, {ID})
        self.api("runs", request("2" * 32), 409)
        self.api("runs", request(suite="compatibility"), 409)
        self.api(f"runs/{ID}/result", expected=409)
        self.agent.sample_ready(
            {
                "cpu_pct": 4.2,
                "gpu": None,
                "system": None,
                "ollama": None,
                "error": "gpu_unavailable",
            }
        )
        first = self.api(f"runs/{ID}/events?after=0")
        self.assertEqual(
            [e["kind"] for e in first["events"]],
            ["run_started", "environment_validated", "system_sample"],
        )
        self.api(f"runs/{ID}/events?after=4", expected=400)
        self.api(f"runs/{ID}/cancel", {"signal": 9}, 400)
        self.assertEqual(self.api(f"runs/{ID}/cancel", {})["run"]["status"], "cancelling")
        self.wait()
        self.assertEqual(self.api(f"runs/{ID}/cancel", {})["run"]["status"], "cancelled")
        remaining = self.api(f"runs/{ID}/events?after=3")
        self.assertEqual(remaining["events"][0]["kind"], "run_completed")
        self.assertEqual(remaining["run"]["last_seq"], 4)
        self.assertIsNone(self.api(f"runs/{ID}/result")["report"])
        self.assertEqual(self.api("runs", request())["run"]["status"], "cancelled")
        self.assertEqual(len(self.calls), 1)

    def test_terminal_artifact_restart_and_interrupted_recovery(self):
        self.api("runs", request())
        self.wait()
        result = self.api(f"runs/{ID}/result")
        self.assertEqual(result["report"], DIAGNOSTIC)
        self.assertEqual(result["run"]["status"], "succeeded")
        with AgentContext(self.db) as fresh:
            fresh.authenticate("Bearer " + self.token)
            self.assertEqual(fresh.result(ID)["report"], DIAGNOSTIC)
        # A hard restart can leave the active row with only its committed events.
        with sqlite3.connect(self.db) as db:
            stale = result["run"] | {"status": "running", "last_seq": 2}
            db.execute("UPDATE runs SET metadata=?, report=NULL", (json.dumps(stale),))
            db.execute("DELETE FROM events WHERE seq>2")
        db.close()
        with AgentContext(self.db) as fresh:
            self.assertEqual(fresh.start(request())["status"], "interrupted")
            self.assertIsNone(fresh.result(ID)["report"])
            self.assertEqual(fresh.events(ID, 2)["events"][0]["data"]["error"], "agent_restarted")
            self.assertEqual(fresh.events(ID, 3)["events"], [])
            self.assertIsNone(fresh.worker)

    def test_completed_qualification_preserves_mixed_outcomes_after_restart(self):
        self.api("runs", request())
        self.wait()
        fixture = MixedPerformance()
        events = []
        with capture(lambda kind, data: events.append((kind, data))):
            report = asyncio.run(
                qualify(fixture.provider, DIGEST, live=True, sample=fixture.sample, memory=ram)
            )
        self.assertEqual(report["scope"], "injected")
        self.assertTrue(report["complete"], report.get("error"))
        # Stub Windows and the approved model only inside the isolated HTTP test.
        report.update(scope="live", platform="win32")
        report["checks"]["model"].update(tag=CONFIG.model, digest=CONFIG.digest)
        report = json.loads(json.dumps(report))

        def replay(config, settings, emit, stop):
            # Bound durable writes on Windows. The native contract test streams every event.
            first = next(d for k, d in events if k == "generation_completed")
            for kind, data in events:
                if kind == "model_identity":
                    emit(kind, {**data, "tag": config.model, "digest": config.digest})
                elif kind in ("environment_validated", "task_completed") or data is first:
                    emit(kind, data)
            return report

        self.agent.runner = replay
        name = "2" * 32
        launch = request(name, suite="qualification")
        self.api("runs", launch)
        self.wait(timeout=30)
        result = self.api(f"runs/{name}/result")
        self.assertEqual(result["run"]["status"], "succeeded", result["run"]["error"])
        self.assertIsNone(result["run"]["error"])
        self.assertEqual(result["report"], report)
        cursor = result["run"]["last_seq"] - 1
        final = self.api(f"runs/{name}/events?after={cursor}")["events"][0]
        self.assertEqual(final["data"]["execution_status"], "completed")
        self.assertEqual(
            final["data"]["outcomes"],
            {
                "scheduled": 49,
                "captured": 49,
                "runtime_successes": 45,
                "runtime_failures": 4,
                "evaluation_misses": 4,
            },
        )
        with AgentContext(self.db) as fresh:
            fresh.authenticate("Bearer " + self.token)
            self.assertEqual(fresh.start(launch), result["run"])
            self.assertEqual(fresh.result(name)["report"], report)
            self.assertEqual(fresh.events(name, cursor)["events"], [final])
            self.assertIsNone(fresh.worker)

    def test_unfinished_or_inconsistent_qualification_cannot_complete(self):
        self.api("runs", request())
        self.wait()
        source = (SERVICE.parents[1] / "apps/lab/fixtures/baseline-v11.json").read_bytes()
        for index, (change, error) in enumerate(
            [
                (
                    lambda r: r.update(complete=False, error="ollama_unreachable"),
                    "ollama_unreachable",
                ),
                (lambda r: r.update(complete=False), "incomplete_schedule"),
                (lambda r: None, "invalid_trace"),
                (lambda r: r.update(seed=0), "invalid_schedule"),
                (lambda r: r["rows"].pop(), "invalid_schedule"),
                (lambda r: r["rows"].__setitem__(0, r["rows"][1]), "invalid_qualification"),
                (lambda r: r["summary"]["full"].update(succeeded=1), "invalid_summary"),
                (lambda r: r["checks"]["model"].update(digest="0" * 64), "invalid_model"),
                (
                    lambda r: r["checks"]["resident"]["provider"].update(placement="cpu"),
                    "cpu_offload",
                ),
                (lambda r: r["interruption"][0].update(cancelled=False), "invalid_interruption"),
            ],
            2,
        ):
            with self.subTest(error=error):
                report = json.loads(source)
                report.update(scope="live", platform="win32")
                report["checks"]["model"].update(tag=CONFIG.model, digest=CONFIG.digest)
                change(report)
                self.agent.runner = lambda *_, result=report: result
                name = f"{index:032x}"
                self.api("runs", request(name, suite="qualification"))
                self.wait()
                result = self.api(f"runs/{name}/result")
                self.assertEqual(result["run"]["status"], "failed")
                self.assertEqual(result["run"]["error"], error)
                self.assertEqual(
                    result["report"],
                    None if report["complete"] and error != "invalid_trace" else report,
                )
                final = self.api(f"runs/{name}/events?after=1")["events"][0]
                self.assertEqual(final["data"]["execution_status"], "failed")
                self.assertNotIn("outcomes", final["data"])

    def test_diagnostic_required_for_specific_digest_and_checkout(self):
        self.api("runs", request())
        self.wait()
        self.api("runs", request("2" * 32, suite="compatibility"))
        self.wait()
        self.api(
            "runs",
            request(
                "3" * 32, suite="qualification", configuration="heldout", repeats=5, seed=2**31 - 1
            ),
        )
        self.wait()
        for change in (Config("a" * 40, "e" * 64), Config("b" * 40, CONFIG.digest)):
            with (
                AgentContext(self.db, change) as updated,
                self.assertRaisesRegex(Fault, "diagnostic_required"),
            ):
                updated.start(request("4" * 32, suite="qualification"))

    def test_paging_malformed_event_limit_and_private_exception_redaction(self):
        def many(config, settings, emit, stop):
            for count in range(160):
                emit("compatibility_progress", {"completed": count})
            emit("unknown", {"payload": "private"})

        self.agent.runner = many
        self.api("runs", request(suite="compatibility"))
        # Each event commits to a real SQLite file. Check forward progress
        # instead of requiring all 160 durable writes to fit a single interval.
        cursor = 0
        for _ in range(12):
            self.agent.worker.join(5)
            if not self.agent.worker.is_alive():
                break
            observed = self.api("health")["latest"]["last_seq"]
            self.assertGreater(observed, cursor, "Event journal stopped advancing")
            cursor = observed
        self.assertFalse(self.agent.worker.is_alive(), "Event producer did not finish")
        first = self.api(f"runs/{ID}/events?after=0")
        self.assertEqual(len(first["events"]), 128)
        last = self.api(f"runs/{ID}/events?after=128")
        self.assertEqual([e["seq"] for e in last["events"]], list(range(129, 163)))
        self.assertEqual(last["run"]["error"], "invalid_event")
        self.assertNotIn("private", json.dumps(last))
        self.agent.runner = lambda c, s, emit, stop: emit("error", {"reason": "x" * 65536})
        self.api("runs", request("2" * 32))
        self.wait()
        self.assertEqual(self.api("health")["latest"]["error"], "trace_limit")

        def crash(*args):
            raise RuntimeError("private path")

        self.agent.runner = crash
        self.api("runs", request("3" * 32))
        self.wait()
        self.assertEqual(self.api("health")["latest"]["error"], "worker_failed")
        self.assertNotIn(b"private", self.db.read_bytes())


class AgentContext(Agent):
    def __init__(self, db, config=CONFIG):
        super().__init__(db, config)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
