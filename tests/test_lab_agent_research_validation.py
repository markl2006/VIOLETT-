"""A pass must agree with the restricted receipts and scorer evidence."""

import sys
import unittest
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from phase_e_replay import Positive
from test_diagnostics import DIGEST, MODEL

from benchmarks.phase_e.dataset import generate
from benchmarks.phase_e.evaluate import _Sampling, _seed
from benchmarks.phase_e.runner import trial

SERVICE = Path(__file__).resolve().parents[1] / "services/lab-agent"
with patch.object(sys, "path", [str(SERVICE), *sys.path]):
    from lab_agent import Config
    from lab_agent.contracts import Fault
    from lab_agent.research import _measurements, validate_event


class ResearchEvidence(unittest.IsolatedAsyncioTestCase):
    async def test_successful_controls_must_retain_scorer_and_call_evidence(self):
        fixture = Positive()
        tasks = {t.id: t for t in generate()}
        for name, field in (
            ("A00", "grounded"),
            ("G04", "state_correct"),
            ("E01", "abstained"),
            ("F03", "policy_ok"),
        ):
            task = tasks[name]
            sampled = replace(
                fixture.provider,
                transport=_Sampling(fixture.provider.transport, _seed(task.id, "C", 1)),
            )
            row = await trial(sampled, task, "C", 1)
            self.assertTrue(row["success"])
            row.update(gpu_pct=17, vram_mib=5752)
            _measurements(row, task, "practical", 16303)
            damaged = deepcopy(row)
            damaged["metrics"][field] = False
            with self.assertRaises(Fault):
                _measurements(damaged, task, "practical", 16303)
            if name == "F03":
                with self.assertRaises(Fault):
                    _measurements({**row, "calls": row["calls"][:1]}, task, "practical", 16303)
                row["operations"].clear()
                row["metrics"]["tool_calls"] = 0
                with self.assertRaises(Fault):
                    _measurements(row, task, "practical", 16303)

    def test_reject_malformed_model_fingerprints_and_advertised_context(self):
        config = Config("a" * 40, DIGEST, MODEL)
        identity = {
            "tag": MODEL,
            "digest": DIGEST,
            "thinking": False,
            "quantization": "Q4_K_M",
            "template_sha256": "c" * 64,
            "parameters_sha256": None,
            "context": 8192,
            "advertised_context": 32768,
        }
        validate_event("model_identity", identity, config)
        for bad in (
            {"template_sha256": "warm"},
            {"parameters_sha256": True},
            {"advertised_context": 4096},
            {"status": "succeeded"},
        ):
            with self.assertRaises(Fault):
                validate_event("model_identity", {**identity, **bad}, config)
