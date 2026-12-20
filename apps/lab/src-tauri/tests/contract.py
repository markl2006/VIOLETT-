"""Rust integration fixture. Transient loopback and injected benchmark providers only."""

import asyncio
from unittest.mock import patch

import httpx
import worker
from lab_agent import Agent, Config, Server
from test_diagnostics import DIGEST, MODEL, Fixture, ram
from test_lab_agent import MixedPerformance
from test_qualification_v11 import Heldout

from benchmarks.diagnostics import diagnose
from benchmarks.lab_trace import capture
from benchmarks.qualification import qualify


def fixture(config, settings, emit, stop):
    if settings.suite == "compatibility":
        if getattr(fixture, "repeat", False):
            stop.wait(10)
        fixture.repeat = True
        return {"tests": 1, "outcome": "OK", "exit_code": 0, "platform": "win32"}
    if settings.suite == "phase_1_adapter":
        driver = Fixture()
        client = httpx.AsyncClient

        def offline(**kwargs):
            return client(**{**kwargs, "transport": driver.provider.transport})

        with (
            patch("httpx.AsyncClient", offline),
            patch("benchmarks.diagnostics._sample", driver.sample),
        ):
            report = worker.dispatch(config, settings, emit)
        assert len(driver.chats) == 20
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
    agent = Agent(":memory:", Config("c" * 40, DIGEST, MODEL), runner=fixture)
    server = Server(agent, port=0)
    print(server.server_port, agent.begin_pair(), flush=True)
    server.serve_forever()
