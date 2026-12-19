"""Rust integration fixture. Transient loopback and injected benchmark providers only."""

import asyncio
import sys
import time

from lab_agent import Agent, Config, Server
from lab_agent.management import Management
from lab_agent.server import Handler
from test_diagnostics import DIGEST, MODEL, Fixture, ram
from test_lab_agent import MixedPerformance
from test_lab_landscape import Driver, injected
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


class TrialHandler(Handler):
    """Drop one accepted reply and simulate a supervised child boot in memory."""

    def _reply(self, status, data):
        if self.path != "/v1/updates/approve" or status != 200:
            return super()._reply(status, data)
        pc = self.server.agent
        first = None

        def notify(event):
            nonlocal first
            assert event["event"] == "handshake"
            first = first or time.monotonic()
            if time.monotonic() - first >= 4:
                pc.management.update({"phase": "idle", "reason": None, "offer": None})

        with pc.lock:
            pc.config = Config("d" * 40, DIGEST, MODEL)
            Management(
                pc,
                {
                    "version": "1.1.0",
                    "supervisor_version": "1.0.0",
                    "min_mac": "0.4.0",
                    "status": {"phase": "verifying", "reason": None, "offer": None},
                },
                notify,
            )
        self.close_connection = True


if __name__ == "__main__":
    agent = Agent(":memory:", Config("c" * 40, DIGEST, MODEL), runner=fixture)
    offer = {
        "version": "1.1.0",
        "min_mac": "0.4.0",
        "protocol": 1,
        "id": "a" * 64,
        "signer": "b" * 64,
        "commit": "d" * 40,
        "notes": "Test release",
    }
    Management(
        agent,
        {
            "version": "1.0.0",
            "supervisor_version": "1.0.0",
            "min_mac": "0.4.0",
            "status": {"phase": "available", "reason": None, "offer": offer},
        },
        lambda _: None,
    )
    server = Server(agent, port=0)
    if sys.argv[1:] == ["--trial"]:
        server.RequestHandlerClass = TrialHandler
    print(server.server_port, agent.begin_pair(), flush=True)
    server.serve_forever()
