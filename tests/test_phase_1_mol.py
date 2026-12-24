"""Exercise Phase 1 family approvals and complete batched reports without a live GPU."""

import asyncio
import json
import sys
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import replace
from itertools import groupby
from unittest.mock import patch

import httpx
import pytest
from test_lab_agent import CONFIG, SERVICE, request
from test_lab_agent_registry import CANDIDATE, CANDIDATE_DIGEST, PairedFixture

from benchmarks.phase_1_adapter import evaluate as adapter
from benchmarks.phase_1_adapter import full, mol_eval
from violett.prime.routing import ModelError

with patch.object(sys, "path", [str(SERVICE), *sys.path]):
    import worker
    from lab_agent.adapter_preflight import identity_status
    from lab_agent.contracts import Config, Fault, Settings, decode, encode
    from lab_agent.phase_1_adapter import check_full_artifact, validate

PAIR = replace(CONFIG, candidate_model=CANDIDATE, candidate_digest=CANDIDATE_DIGEST)
MAP = {
    family: {"tag": f"violett-adapter-v10-{family}:latest", "digest": str(i) * 64}
    for i, family in enumerate(mol_eval.FAMILIES, start=1)
}
APPROVED = replace(PAIR, candidate_models_by_family=MAP)
OPTIONS = request(suite=full.SUITE)["settings"]
SETTINGS = Settings.parse(OPTIONS, APPROVED)


def test_family_map_is_local_and_all_or_nothing(tmp_path):
    for approval in (CONFIG, PAIR, APPROVED):
        path = tmp_path / "approval.json"
        path.write_text(encode(approval.to_wire()), encoding="utf-8")
        assert Config(**decode(path.read_bytes())) == approval
    assert "family_approvals" not in Settings.parse(OPTIONS, PAIR).to_wire()
    assert Settings.parse(SETTINGS.to_wire(), APPROVED) == SETTINGS
    for changed in (
        {f: row for f, row in MAP.items() if f != "memory"},
        {**MAP, "planning": MAP["memory"]},
        {**MAP, "tools": {**MAP["tools"], "digest": "bad"}},
        {**MAP, "tools": {**MAP["tools"], "tag": CONFIG.model}},
        {**MAP, "tools": {**MAP["tools"], "tag": "another:cloud"}},
    ):
        with pytest.raises(Fault, match="model_identity_mismatch"):
            replace(PAIR, candidate_models_by_family=changed)
    modified = SETTINGS.to_wire()
    modified["family_approvals"][0]["digest"] = "0" * 64
    with pytest.raises(Fault, match="model_identity_mismatch"):
        Settings.parse(modified, APPROVED)
    with pytest.raises(Fault, match="model_identity_mismatch"):
        Settings.parse(SETTINGS.to_wire(), PAIR)


class FamilyDriver(PairedFixture):
    def __init__(self):
        super().__init__(CONFIG.model, CONFIG.digest)
        self.tags.update({row["tag"]: row["digest"] for row in MAP.values()})

    def handle(self, request):
        response = super().handle(request)
        if (
            request.url.path == "/api/show"
            and json.loads(request.content)["model"] == MAP["tools"]["tag"]
        ):
            info = response.json()
            if self.fault == "family_window":
                info["model_info"]["qwen35.context_length"] = 131072
            if self.fault == "family_template":
                info["template"] = "unapproved template"
            if self.fault == "family_quant":
                info["details"]["quantization_level"] = "Q8_0"
            return httpx.Response(200, json=info)
        return response


@pytest.fixture
def driver(monkeypatch):
    driver = FamilyDriver()
    client = httpx.AsyncClient

    def offline(**kwargs):
        return client(**{**kwargs, "transport": driver.provider.transport})

    monkeypatch.setattr(httpx, "AsyncClient", offline)
    monkeypatch.setattr("benchmarks.diagnostics._sample", driver.sample)
    monkeypatch.setattr("test_diagnostics.MODEL", CONFIG.model)
    monkeypatch.setattr("test_diagnostics.DIGEST", CONFIG.digest)
    return driver


@pytest.mark.parametrize(
    "fault", ["missing", "digest", "family_window", "family_template", "family_quant"]
)
def test_one_bad_family_blocks_before_first_prompt(driver, fault):
    driver.fault = fault
    tag = MAP["tools"]["tag"]
    if fault == "missing":
        del driver.tags[tag]
    elif fault == "digest":
        driver.tags[tag] = "0" * 64
    assert identity_status(APPROVED) == "model_identity_mismatch"
    assert not driver.operations
    for settings in (
        SETTINGS,
        Settings.parse(request(suite="phase_1_adapter")["settings"], APPROVED),
    ):
        with pytest.raises(ModelError, match="model_identity_mismatch"):
            worker.dispatch(APPROVED, settings, lambda *_: None)
        assert not driver.chats


def test_oracle_family_deltas_and_router_accuracy():
    pairs = [
        {"family": family, "baseline": baseline, "candidate": candidate}
        for family in mol_eval.FAMILIES
        for baseline, candidate in [(0, 1), (1, int(family != "memory"))]
    ]
    traces = [{"routing_correct": i < 4} for i in range(10)]
    expected = {"family_deltas": dict.fromkeys(mol_eval.FAMILIES, 0.5) | {"memory": 0}}
    assert mol_eval.metrics(pairs, traces, mol_eval.ORACLE) == expected
    assert mol_eval.metrics(pairs, traces, mol_eval.ROUTER) == {**expected, "routing_accuracy": 0.4}


def test_full_paired_diagnostics_share_baseline_and_load_each_adapter_once(driver):
    assert identity_status(APPROVED) == "verified"
    assert not driver.operations
    groups = full.load_sets()
    heldout = groups["heldout_ext"] + groups["heldout"]
    fixtures = [f for group in groups.values() for f in group]
    driver.baseline_answers = {f.task: "wrong" for f in fixtures}
    driver.answers = {f.task: f.expected if f.family == "planning" else "wrong" for f in fixtures}
    events = []

    def capture(kind, data):
        if kind in ("model_identity", "environment_validated", "task_started", "task_completed"):
            events.append((kind, data))

    # Exercise a wrong-family prediction and an explicit fallback even if the corpus changes.
    predictions = {heldout[0].task: "base", heldout[1].task: "tools"}
    with patch.object(mol_eval, "route", lambda task: (predictions.get(task, "planning"), 0.5)):
        report = worker.dispatch(APPROVED, SETTINGS, capture)
        check_full_artifact(report)
        validate(report, SETTINGS, events, APPROVED)
        assert "private" not in encode([events, report])
        assert set(report["suites"]) == full.SETS.keys() | set(mol_eval.SUITES)
        assert report["passed"] is report["primary"]["passed"]
        assert len(driver.chats) == 640 and driver.resident is None
        loads = [
            (tag, len(list(rows)))
            for tag, rows in groupby(tag for op, tag in driver.operations if op == "chat")
        ]
        assert loads[:2] == [(CONFIG.model, 280), (CANDIDATE + ":latest", 280)]
        assert loads[2:] == [
            (pin["tag"], 8 + (38 if f == "planning" else int(f == "tools")))
            for f, pin in MAP.items()
        ] + [(CONFIG.model, 1)]
        oracle = report["suites"][mol_eval.ORACLE]
        router = report["suites"][mol_eval.ROUTER]
        assert oracle["result"]["family_deltas"] == {f: float(f == "planning") for f in MAP}
        assert all(t["routing_correct"] for t in oracle["traces"])
        assert router["result"]["routing_accuracy"] == sum(
            predictions.get(f.task, "planning") == f.family for f in heldout
        ) / len(heldout)
        assert router["traces"][0]["candidate_model"] == CONFIG.model
        assert router["traces"][1]["candidate_model"] == MAP["tools"]["tag"]
        for child in (oracle, router):
            assert child["complete"] and len(child["checks"]["family_models"]) == 5
            assert [row["id"] for row in child["traces"]] == [f.id for f in heldout]
            assert [row["id"] for row in child["result"]["per_fixture"]] == [f.id for f in heldout]

        for mutate in (
            lambda r: r["result"].update(routing_accuracy=0.99),
            lambda r: r["result"]["family_deltas"].update(tools=0.8),
            lambda r: r["traces"][0].update(routing_predicted="tools"),
            lambda r: r["traces"][0].update(baseline_latency_ms=-1),
            lambda r: r["checks"]["family_models"][0].update(digest="0" * 64),
        ):
            changed = deepcopy(report)
            mutate(changed["suites"][mol_eval.ROUTER])
            with pytest.raises(Fault):
                validate(changed, SETTINGS, events, APPROVED)
        events[-1][1]["routing_predicted"] = "wrong"
        with pytest.raises(Fault, match="invalid_trace"):
            validate(report, SETTINGS, events, APPROVED)
        router["result"]["family_deltas"]["reasoning"] = "private"
        with pytest.raises(Fault, match="restricted_artifact"):
            check_full_artifact(report)


def test_standalone_diagnostics_verify_40_baselines_then_80_grouped_candidates(monkeypatch):
    groups = full.load_sets()
    fixtures = groups["heldout_ext"] + groups["heldout"]
    answers = {f.task: f.expected for f in fixtures}
    actions = []

    @asynccontextmanager
    async def checked_arm(provider):
        assert provider.allow_thinking and provider.deterministic and provider.context == 65536
        assert not actions or actions[-1][0] == "stop"
        actions.append(("start", provider.model))

        async def verify():
            assert actions[-1] == ("call", provider.model)
            actions.append(("verified", provider.model))

        try:
            yield provider, verify
        finally:
            actions.append(("stop", provider.model))

    async def answer(provider, task):
        actions.append(("call", provider.model))
        return "wrong" if provider.model == CONFIG.model else answers[task]

    monkeypatch.setattr(adapter, "_answer", answer)
    config = {"baseline_model": CONFIG.model, "family_approvals": APPROVED.family_approvals()}
    reports = asyncio.run(mol_eval.evaluate(config, arm_context=checked_arm))
    base = CONFIG.model
    assert actions[:82] == [("start", base)] + [("call", base), ("verified", base)] * 40 + [
        ("stop", base)
    ]
    assert [tag for op, tag in actions if op == "start" and tag != base] == [
        p["tag"] for p in MAP.values()
    ]
    assert sum(op == "verified" for op, tag in actions) == 120
    assert actions[-1][0] == "stop"
    for name in mol_eval.SUITES:
        assert reports[name]["checks"] and reports[name]["complete"]
        assert reports[name]["result"]["n_fixtures"] == 40
    assert reports[mol_eval.ORACLE]["result"]["delta"] == 1.0
    assert reports[mol_eval.ORACLE]["result"]["passed"] is True


def test_existing_single_set_still_uses_only_the_selected_candidate(driver):
    settings = Settings.parse(
        request(suite="phase_1_adapter", candidate_model=CANDIDATE)["settings"], APPROVED
    )
    assert settings.family_approvals is None
    report = worker.dispatch(APPROVED, settings, lambda *_: None)
    assert "family_models" not in report["checks"]
    assert [tag for op, tag in driver.operations if op == "chat"] == (
        [CONFIG.model] * 10 + [CANDIDATE + ":latest"] * 10
    )
    assert driver.resident is None


def test_model_errors_follow_shared_baseline_and_routed_calls(driver):
    """Scoring failures are local to fixture arms and remain bound to journal evidence."""
    driver.fault = "ignored_think"
    events = []

    def capture(kind, data):
        if kind in ("model_identity", "environment_validated", "task_started", "task_completed"):
            events.append((kind, data))

    report = worker.dispatch(APPROVED, SETTINGS, capture)
    validate(report, SETTINGS, events, APPROVED)
    assert len(driver.chats) == 640
    for name in (*mol_eval.SUITES, "heldout_ext"):
        row = report["suites"][name]["traces"][0]
        assert row["baseline_error"] == row["candidate_error"] == "model_error:output_limit"
        assert row["baseline_score"] == row["candidate_score"] == 0
    routed = report["suites"][mol_eval.ROUTER]["traces"][0]
    original = routed["baseline_error"]
    routed["baseline_error"] = "model_error:provider_timeout"
    with pytest.raises(Fault, match="invalid_adapter_report"):
        validate(report, SETTINGS, events, APPROVED)
    routed["baseline_error"] = original
    routed["candidate_error"] = "model_error:provider_timeout"
    with pytest.raises(Fault, match="invalid_trace"):
        validate(report, SETTINGS, events, APPROVED)
