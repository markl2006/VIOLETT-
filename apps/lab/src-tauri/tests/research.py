"""Produce a transient Windows contract envelope only from injected fixtures."""

import asyncio
import json
import sys

from phase_e_replay import Positive
from test_diagnostics import DIGEST, MODEL, Fixture, ram

from benchmarks import lab_trace
from benchmarks.phase_e.evaluate import evaluate


async def envelope(mode):
    fixture = Positive() if mode == "equal_budget" else Fixture()
    commit = "c" * 40
    events = []
    with lab_trace.capture(lambda kind, data: events.append((kind, data))):
        report = await evaluate(
            fixture.provider,
            DIGEST,
            commit=commit,
            live=True,
            mode=mode,
            sample=fixture.sample,
            memory=ram,
        )
    assert report["scope"] == "injected"
    assert len(report["rows"]) == 902
    assert all(row["success"] == (mode == "equal_budget") for row in report["rows"])
    suite = report["suite"]
    events.insert(0, ("run_started", {"suite": suite, "commit": commit, "digest": DIGEST}))
    events.append(
        ("run_completed", {"execution_status": "completed", "status": "succeeded", "error": None})
    )
    return {
        "v": 1,
        "run": {
            "id": "b" * 32,
            "settings": {
                "suite": suite,
                "model": MODEL,
                "context": 8192,
                "repeats": 2,
                "configuration": "baseline",
                "seed": 313,
            },
            "utc": report["utc"],
            "commit": commit,
            "last_seq": len(events),
            "status": "succeeded",
            "error": None,
        },
        "events": [
            {"seq": i, "utc": report["utc"], "kind": kind, "data": data}
            for i, (kind, data) in enumerate(events, 1)
        ],
        # Like contract.py, stub the two Windows-only wire fields in memory.
        "report": {**report, "scope": "live", "platform": "win32"},
    }


if __name__ == "__main__":
    print(json.dumps(asyncio.run(envelope(sys.argv[1])), allow_nan=False))
