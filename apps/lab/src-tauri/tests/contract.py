"""Rust integration fixture. Transient loopback and injected benchmark providers only."""

import asyncio
import sys
from collections import Counter
from unittest.mock import patch

import httpx
import worker
from lab_agent import Agent, Config, Server
from lab_agent.adapter_preflight import identity_status
from lab_agent.development import Development
from lab_agent.phase_1_adapter import FIXTURE_DIRS
from test_diagnostics import DIGEST, MODEL, Fixture, ram
from test_lab_agent import MixedPerformance
from test_lab_agent_registry import CANDIDATE, CANDIDATE_DIGEST, PairedFixture
from test_lab_landscape import Driver, injected
from test_qualification_v11 import Heldout

from benchmarks.diagnostics import diagnose
from benchmarks.lab_trace import capture
from benchmarks.qualification import qualify
from violett.prime.gate import load_fixtures


def offline_ollama(driver):
    client = httpx.AsyncClient

    def offline(**kwargs):
        return client(**{**kwargs, "transport": driver.provider.transport})

    return patch("httpx.AsyncClient", offline)


def paired_driver(config):
    driver = PairedFixture(MODEL, DIGEST)
    for entry in config.family_approvals() or []:
        driver.tags[entry["tag"]] = entry["digest"]
    return driver


def check_identity(config):
    driver = paired_driver(config)
    with offline_ollama(driver):
        status = identity_status(config)
    assert not driver.operations  # Health must never start inference or stop a model.
    return status


def fixture(config, settings, emit, stop):
    if settings.suite == "compatibility":
        if getattr(fixture, "repeat", False):
            stop.wait(10)
            # The cancellation exercise must not start another simulation.
            return {"tests": 1, "outcome": "OK", "exit_code": 0, "platform": "win32"}
        fixture.repeat = True
        return {
            "tests": 1,
            "outcome": "OK",
            "exit_code": 0,
            "platform": "win32",
            "simulations": asyncio.run(worker.simulations()),
        }
    if settings.suite in ("phase_1_adapter", "phase_1_adapter_full"):
        driver = paired_driver(config)
        directories = (
            FIXTURE_DIRS.values()
            if settings.suite == "phase_1_adapter_full"
            else (FIXTURE_DIRS[settings.configuration],)
        )
        fixtures = [f for directory in directories for f in load_fixtures(directory)]
        if settings.suite == "phase_1_adapter_full":
            # The primary loses despite diagnostic gains. Exercise 1/56 and 27/56
            # family rates across Python JSON, Rust validation and archive replay.
            seen = Counter()
            for f in fixtures:
                seen[f.family] += 1
                driver.baseline_answers[f.task] = f.expected if seen[f.family] == 1 else "wrong"
                driver.answers[f.task] = f.expected if seen[f.family] > 29 else "wrong"
        elif settings.candidate_model:
            driver.answers = {f.task: f.expected for f in fixtures}
        with (
            offline_ollama(driver),
            patch("benchmarks.diagnostics._sample", driver.sample),
        ):
            report = worker.dispatch(config, settings, emit)
        assert len(driver.chats) == 2 * len(fixtures) + (80 if settings.family_approvals else 0)
        for child in report.get("suites", {}).values():
            child["platform"] = "win32"
        return {**report, "platform": "win32"}
    with capture(emit):
        if settings.suite == "diagnostic":
            driver = Fixture()
            report = asyncio.run(
                diagnose(
                    driver.provider,
                    DIGEST,
                    live=True,
                    sample=driver.sample,
                    tool_diagnostics=True,
                )
            )
        elif settings.suite in ("ifeval", "mmlu_pro"):
            # One unfinished generation alongside scripted wrong answers.
            report = asyncio.run(injected(config, settings, Driver("limit")))
        else:
            driver = Heldout() if settings.configuration == "heldout" else MixedPerformance()
            report = asyncio.run(
                qualify(
                    driver.provider,
                    DIGEST,
                    live=True,
                    sample=driver.sample,
                    memory=ram,
                    suite=settings.configuration,
                )
            )
    assert report["scope"] == "injected"
    # Stub only the two Windows wire fields in this isolated contract test.
    # The fixture never writes a benchmark file or touches real agent state.
    return {**report, "scope": "live", "platform": "win32"}


if __name__ == "__main__":
    families = None
    if "--mol" in sys.argv:
        families = {
            family: {"tag": f"violett-adapter-v10-{family}:latest", "digest": str(i) * 64}
            for i, family in enumerate(
                ("memory", "planning", "reasoning", "robustness", "tools"), 1
            )
        }
    approved = Config("c" * 40, DIGEST, MODEL, CANDIDATE, CANDIDATE_DIGEST, families)
    agent = Agent(":memory:", approved, runner=fixture)
    # Exercise the actual authenticated manager routes without touching a checkout.
    development = Development(
        agent, lambda target, attempt: development.publish("ready", target, attempt)
    )
    server = Server(agent, port=0)
    print(server.server_port, agent.begin_pair(), flush=True)
    with patch("lab_agent.adapter_preflight.identity_status", check_identity):
        server.serve_forever()
