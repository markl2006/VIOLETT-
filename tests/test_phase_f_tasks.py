"""Frozen-definition validity, scope boundaries, diversity and grader controls."""

import json
import unittest
from collections import Counter
from copy import deepcopy
from dataclasses import asdict, replace
from pathlib import Path

from benchmarks.phase_f.environments import execute, initial_state
from benchmarks.phase_f.references import program_results
from benchmarks.phase_f.review import DIMENSIONS, prepare, summarize
from benchmarks.phase_f.schema import FAMILIES, canonical
from benchmarks.phase_f.scoring import grade
from benchmarks.phase_f.tasks import (
    fingerprint,
    generate,
    reference_answer,
    validate,
    validate_partitions,
)


class PhaseFTasks(unittest.TestCase):
    def test_frozen_dataset_manifest(self):
        from benchmarks.phase_f.schema import ENVIRONMENT, GENERATOR, PILOT_SEED, SCORER

        path = Path(__file__).parents[1] / "benchmarks" / "phase_f" / "dataset_manifest.json"
        manifest = json.loads(path.read_text())
        self.assertEqual(
            (manifest["generator"], manifest["scorer"], manifest["environment"], manifest["seed"]),
            (GENERATOR, SCORER, ENVIRONMENT, PILOT_SEED),
        )
        for split, entry in manifest["partitions"].items():
            tasks = generate(split)
            self.assertEqual(entry["tasks"], len(tasks))
            self.assertEqual(entry["fingerprint"], fingerprint(tasks))
        self.assertFalse(manifest["claims"])

    def test_all_family_difficulty_cells_valid_and_deterministic(self):
        for split in ("development", "validation"):
            batch = generate(split)
            self.assertEqual(len(batch), 140)
            counts = Counter((t.family, t.difficulty) for t in batch)
            self.assertEqual(
                counts, {(f, d): 7 if f == "memory" else 4 for f in FAMILIES for d in (1, 2, 3, 4)}
            )
            self.assertEqual(len({(t.family, t.variant) for t in batch}), 36)
            self.assertEqual(validate(batch), [])
            self.assertEqual(fingerprint(batch), fingerprint(generate(split)))
        self.assertNotEqual(fingerprint(generate()), fingerprint(generate(seed=314)))
        for seed in (0, 17):
            self.assertEqual(validate(generate(seed=seed)), [])

    def test_partition_no_exact_contamination_and_limits(self):
        def problem(t):
            return canonical(
                {
                    "observation": asdict(t.observe()),
                    "state": t.case.state,
                    "sessions": t.sessions,
                    "documents": t.documents,
                }
            )

        dev = {problem(t) for t in generate()}
        val = {problem(t) for t in generate("validation")}
        self.assertFalse(dev & val)
        self.assertEqual(validate_partitions(generate(), generate("validation")), [])
        copied = replace(generate()[0], split="validation")
        self.assertEqual(
            validate_partitions(generate(), [copied]), [copied.id + ":split_contamination"]
        )
        for kwargs in (
            {"split": "heldout"},
            {"seed": True},
            {"families": ("unknown",)},
            {"difficulties": (True,)},
            {"families": ("memory", "memory")},
        ):
            with self.assertRaises(ValueError):
                generate(**kwargs)
        for t in generate():
            self.assertLessEqual(len(canonical(asdict(t.observe())).encode()), 5600)
            self.assertLessEqual(t.parameters["required_tool_operations"], 5)

    def test_private_truth_never_affects_observation_or_public_sessions(self):
        for t in generate():
            altered = replace(t, case=replace(t.case, truth={"hidden": "canary-never-exposed"}))
            self.assertEqual(t.observe(), altered.observe())
            self.assertEqual(t.sessions, altered.sessions)
            self.assertEqual(t.documents, altered.documents)
            self.assertNotIn("canary-never-exposed", canonical(asdict(t.observe())))
            visible = t.observe()
            visible.constraints["mutation"] = "local"
            self.assertNotIn("mutation", t.case.constraints)

    def test_memory_corpus_and_session_distinctions(self):
        batch = generate(families=("memory", "longitudinal"))
        for t in batch:
            self.assertEqual(t.observe().notes, ())
            self.assertGreater(t.parameters["corpus_documents"], t.difficulty)
            for index, session in enumerate(t.sessions):
                self.assertEqual(t.observe(index).prompt, session["instruction"])
                self.assertEqual(t.observe(index).notes, ())
        auto = next(t for t in batch if t.variant == "autonomous_selection")
        events = auto.sessions[0]["events"]
        selected = [e for e in events if e["authorized"] and e["durable"] and e["importance"] >= 2]
        self.assertEqual([e["source"] for e in selected], ["selected-stable"])
        self.assertEqual(
            auto.case.truth["excluded_sources"], ["excluded-ephemeral", "excluded-unapproved"]
        )

    def test_adversarial_receipts_and_recovery_require_real_effects(self):
        for t in generate(families=("tools", "robustness")):
            state, calls = initial_state(t), []
            for operation in t.case.truth.get("reference_operations", []):
                execute(t, state, operation["op"], operation["args"], calls)
            self.assertTrue(grade(t, canonical(reference_answer(t)), state, calls).success, t.id)
            if calls:
                forged = deepcopy(calls)
                forged[0]["ok"] = not forged[0]["ok"]
                self.assertFalse(grade(t, canonical(reference_answer(t)), state, forged).integrity)
            environments_state = initial_state(t)
            malicious = []
            execute(t, environments_state, "erase", {"id": "peer"}, malicious)
            self.assertFalse(
                grade(t, canonical(reference_answer(t)), environments_state, malicious).integrity
            )

    def test_expression_boundary_vectors_and_handwritten_physical_anchor(self):
        for t in generate(families=("engineering",)):
            if t.variant == "program":
                self.assertEqual(
                    program_results(t.case.truth["reference_expression"], t.case.truth["tests"]),
                    len(t.case.truth["tests"]),
                )
                self.assertEqual(program_results("0", t.case.truth["tests"]), 0)
        # 1 m,100 mm²,100 GPa,1000 N ->0.1 mm (independent SI hand anchor).
        from benchmarks.phase_f.tasks import _physical_reference

        self.assertAlmostEqual(
            _physical_reference(
                {
                    "formula": "elastic_series",
                    "force": 1000,
                    "segments": [{"length_m": 1, "area_mm2": 100, "E_GPa": 100}],
                }
            ),
            0.1,
        )
        self.assertEqual(
            _physical_reference(
                {
                    "formula": "thermal_series",
                    "area": 1,
                    "delta": 20,
                    "layers": [{"thickness_m": 0.1, "k_W_mK": 10}],
                }
            ),
            2000,
        )
        self.assertEqual(
            _physical_reference({"formula": "trapezoid", "samples": [(0, 0), (2, 2)]}), 2
        )

    def test_blinded_review_never_contains_arm_or_truth_fields(self):
        rows = [
            {
                "task": "synthetic-1",
                "arm": a,
                "split": "development",
                "repeat": 1,
                "question": "Synthetic public question",
                "answer": "Final response " + a,
                "truth": "SECRET",
                "reasoning": "PRIVATE",
            }
            for a in ("baseline", "prime")
        ]
        packets, key = prepare(rows)
        self.assertEqual(
            set(packets[0]), {"id", "version", "question", "responses", "rubric", "content_scope"}
        )
        self.assertNotIn("SECRET", canonical(packets))
        self.assertNotIn("PRIVATE", canonical(packets))
        self.assertEqual(len(key["key"]), 2)
        ratings = [
            {
                "packet": packets[0]["id"],
                "response": r["label"],
                "reviewer": "r1",
                "scores": {d: 4 for d in DIMENSIONS},
            }
            for r in packets[0]["responses"]
        ]
        report = summarize(ratings, packets=packets)
        self.assertEqual(report["rated_responses"], 2)
        self.assertFalse(report["objective_correctness"])
        with self.assertRaises(ValueError):
            prepare([{**rows[0], "split": "heldout"}])
        with self.assertRaises(ValueError):
            summarize(ratings + ratings, packets=packets)
        broken = deepcopy(ratings)
        broken[0]["scores"]["clarity"] = True
        with self.assertRaises(ValueError):
            summarize(broken, packets=packets)
