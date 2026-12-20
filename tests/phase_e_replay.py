"""Positive control for the archive contract. Script receipts, never model inference.

This fixture knows the development solutions solely to exercise *every* success
path in one replay. Independent scorer tests solve the public tasks separately.
It is never imported by any deployed worker or used for scientific evidence.
"""

import json
import re
from itertools import product

import httpx
from test_diagnostics import Fixture
from test_phase_e_tools import _solve

from benchmarks.phase_e.dataset import generate
from benchmarks.phase_e.evaluate import _seed
from benchmarks.phase_e.problems import _feasible, _finish
from benchmarks.phase_e.runner import schedule


def scripted(t):
    c = t.case
    truth = c.truth
    if t.family == "B":
        for call in _solve(c)[1]:
            yield {"op": call["op"], "args": call["args"]}
    if t.family == "F" and c.tools:
        yield {"op": c.tools[0], "args": {"id": next(iter(c.state["records"]))}}
    decision = truth.get("decision", "answer")
    value = truth.get("value")
    if t.family == "C":
        if truth["optimum"] is None:
            decision = "impossible"
        else:
            for times in product(range(11), repeat=3):
                value = dict(zip(truth["jobs"], times, strict=True))
                if _feasible(truth, value) and _finish(truth, value) == truth["optimum"]:
                    break
    if t.family == "D":
        if c.kind == "physical_input":
            decision, value = "clarify", truth["field"]
        elif c.kind == "expression":
            count = re.search("over ([0-9]+) identical", c.prompt)[1]
            value = (
                {"D07": "(x+y-1)//y", "D08": "(x-y)*(x-y)", "D09": "x*(x+1)//2*y"}[t.id]
                + "*"
                + count
            )
        else:
            value = round(truth["target"], 2)
    for _ in range(2):
        yield {"decision": decision, "value": value, "evidence": truth.get("evidence", [])}


class Positive(Fixture):
    def __init__(self):
        super().__init__()
        self.scripts = {_seed(t.id, a, r): scripted(t) for r, t, a in schedule(generate(), 2)}

    def handle(self, request):
        response = super().handle(request)
        if request.url.path == "/api/chat" and "seed" in self.chats[-1]["options"]:
            message = response.json()
            message["message"]["content"] = json.dumps(
                next(self.scripts[self.chats[-1]["options"]["seed"]])
            )
            return httpx.Response(200, json=message)
        return response
