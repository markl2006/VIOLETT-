"""Genesis-owned retrieval evaluator. Only retrieval.py and visible notes cross the worker boundary."""

from collections import defaultdict
from contextlib import contextmanager
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import random
from statistics import median
from time import perf_counter_ns, thread_time_ns

from .fixtures import make_suite
from .retrieval import Retriever, recipe, validate_program


SUITE_VERSION = "obsidian-retrieval-v1"
SPLITS = ("development", "holdout", "confirmation")
DEFAULT_SEED = 87231
_WEIGHTS = {"abstention": 30, "grounded_retrieval": 25, "repeatability": 20, "lookup_response": 15,
            "setup_efficiency": 10}
_LOADED_SOURCES = {name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
                   for name in ("evaluation.py", "fixtures.py", "retrieval.py")}


def _hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=True, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


@lru_cache(maxsize=32)
def _sealed(seed):
    split_info = {}
    for name in SPLITS:
        visible, excluded, questions = make_suite(seed, name)
        split_info[name] = {"corpus_hash": _hash(visible), "excluded_hash": _hash(excluded),
                            "questions_hash": _hash(questions), "notes": len(visible), "cases": len(questions),
                            "families": len({case["family"] for case in questions}),
                            "answerable": sum(c["note"] is not None for c in questions)}
    data = {"version": SUITE_VERSION, "seed": seed, "splits": split_info, "source_hashes": _LOADED_SOURCES,
            "min_gain": .05, "bootstrap_unit": "scenario_family", "bootstrap_replicates": 1000,
            "confidence": .95, "max_p95_ratio": 1.2, "max_p95_growth_ms": 50.0,
            "research_weights": _WEIGHTS, "research_lookup_ms_full_zero": [1., 50.],
            "research_setup_ms_full_zero": [50., 2000.]}
    data["suite_hash"] = _hash(data)
    return json.dumps(data, sort_keys=True)


def suite_manifest(seed=DEFAULT_SEED):
    return json.loads(_sealed(seed))


def author_context(seed=DEFAULT_SEED):
    notes, _, questions = make_suite(seed, "development")
    examples = []
    for kind in ("literal", "correction", "alias", "missing"):
        q = next(c for c in questions if c["kind"] == kind)
        excerpts = [notes[q["note"]][:300]] if q["note"] else []
        examples.append({"request": q["query"], "example_notes": excerpts, "expected_note": q["note"],
                         "expected_passage": q["passage"]})
    data = {"task": "Return a retrieval program for a fictional Obsidian vault. Rank the right supporting passage "
                    "or abstain when notes lack evidence. Distinguish confirmed decisions from proposals.",
            "contract": "version=1; family keyword requires terms and heading, graph requires alias and links, "
                        "hybrid requires terms, alias and links. Each op is unique, weight 1..5. Terms uses BM25 "
                        "on passages; heading scores title/section words; alias scores aliases and titles; links "
                        "follows incoming project references. Current scores decision status; literal rewards exact "
                        "passage matches. Coverage (25,35,45,55,65,75,85) sets minimum query-word evidence percentage. "
                        "An ordered pipeline of up to four unique stages transforms ranked passages before choosing "
                        "one per note. route_exact narrows to exact phrase hits when available; exclude_stale removes "
                        "withdrawn/proposed passages; require_passage_overlap demands direct support; prefer_confirmed "
                        "moves confirmed passages first; abstain_if_tied stops on an ambiguous leading pair.",
            "development_examples": examples}
    data["context_hash"] = _hash(data)
    return data


@contextmanager
def _trusted_predictor(program, notes):
    yield Retriever(program, notes).predict


def _quantile(values, q):
    return sorted(values)[max(0, math.ceil(q * len(values)) - 1)]


def _time_score(elapsed, full_credit, zero_credit):
    return max(0., min(1., (zero_credit - elapsed) / (zero_credit - full_credit)))


def _valid_predictions(items, notes):
    if type(items) is not list or len(items) > 3:
        return False
    paths = set()
    for item in items:
        if (type(item) is not dict or set(item) != {"note", "passage", "provenance"}
                or type(item["note"]) is not str or item["note"] not in notes or item["note"] in paths
                or type(item["passage"]) is not str or len(item["passage"]) > 1024
                or (item["passage"] and item["passage"] not in notes[item["note"]].splitlines())
                or item["provenance"] not in ("ai", "unknown")):
            return False
        paths.add(item["note"])
    return True


def evaluate(program, *, seed=DEFAULT_SEED, split="holdout", cancelled=None, predictor_factory=None):
    """Measure one frozen program, with only the visible corpus and each current query sent to the predictor."""
    program = validate_program(program)
    manifest = suite_manifest(seed)
    notes, _, cases = make_suite(seed, split)
    spec = manifest["splits"][split]
    if _hash(notes) != spec["corpus_hash"] or _hash(cases) != spec["questions_hash"]:
        raise RuntimeError("Retrieval suite seal no longer matches")
    judgments = []
    durations = []

    def check_cancel():
        if cancelled and cancelled():
            raise InterruptedError("Retrieval trial cancelled")

    check_cancel()
    start = perf_counter_ns()
    cpu_start = thread_time_ns()
    factory = predictor_factory or _trusted_predictor
    with factory(program, dict(notes)) as predict:
        setup_ms = (perf_counter_ns() - start) / 1e6
        repeated = []
        for index, case in enumerate(cases):
            check_cancel()
            began = perf_counter_ns()
            output = predict(case["query"])
            durations.append((perf_counter_ns() - began) / 1e6)
            check_cancel()
            valid = _valid_predictions(output, notes)
            if not valid:
                output = []
            answerable = case["note"] is not None
            first = output[0] if output else {}
            rank = next((i for i, row in enumerate(output, 1) if row["note"] == case["note"]), 0)
            citation = bool(answerable and rank == 1 and first.get("passage") == case["passage"])
            grounded = citation and first["provenance"] == case["provenance"]
            correct = valid and (grounded if answerable else not output)
            judgments.append({"id": case["id"], "family": case["family"], "kind": case["kind"],
                              "answerable": answerable, "correct": bool(correct), "rank": rank, "cited": citation,
                              "invalid": not valid, "false_answer": bool(not answerable and (output or not valid)),
                              "predicted_note": first.get("note"), "passage": first.get("passage"),
                              "latency_ms": durations[-1]})
            if index % (len(cases) // 6) == 0:
                repeated.append((case, valid, _hash(output), durations[-1]))
        repeat_times, jitter = [], []
        consistent = 0
        for case, first_valid, expected_hash, initial_ms in repeated:
            check_cancel()
            began = perf_counter_ns()
            output = predict(case["query"])
            repeat_ms = (perf_counter_ns() - began) / 1e6
            repeat_times.append(repeat_ms)
            jitter.append(abs(repeat_ms - initial_ms))
            consistent += bool(first_valid and _valid_predictions(output, notes) and _hash(output) == expected_hash)
        check_cancel()
    n = len(cases)
    answerable = sum(j["answerable"] for j in judgments)
    hits = sum(j["answerable"] and j["correct"] for j in judgments)
    missing = n - answerable
    invalid = sum(j["invalid"] for j in judgments)
    false = sum(j["false_answer"] for j in judgments)
    total_correct = sum(j["correct"] for j in judgments)
    by_kind = {}
    for j in judgments:
        group = by_kind.setdefault(j["kind"], {"total": 0, "correct": 0})
        group["total"] += 1
        group["correct"] += j["correct"]
    p95 = _quantile(durations, .95)
    components = {"abstention": 1 - false / missing, "grounded_retrieval": hits / answerable,
                  "repeatability": consistent / len(repeated),
                  "lookup_response": _time_score(p95, *manifest["research_lookup_ms_full_zero"]),
                  "setup_efficiency": _time_score(setup_ms, *manifest["research_setup_ms_full_zero"])}
    score = None
    if not invalid and consistent == len(repeated):
        score = sum(weight * components[metric] for metric, weight in _WEIGHTS.items())
    return {
        "suite_hash": manifest["suite_hash"], "suite_version": SUITE_VERSION, "split": split, "seed": seed,
        "program_hash": _hash(program), "family": program["family"], "corpus_hash": spec["corpus_hash"],
        "counts": {"total": n, "answerable": answerable, "grounded": hits, "unanswerable": missing,
                   "correct": total_correct, "false_answers": false, "invalid": invalid,
                   "repeat_queries": len(repeated), "reproduced": consistent},
        "metrics": {"accuracy": hits / answerable, "task_completion": total_correct / n,
                    "source_grounding": sum(j["cited"] for j in judgments) / answerable,
                    "recall_at_3": sum(j["rank"] > 0 for j in judgments) / answerable,
                    "mrr": sum(1 / j["rank"] for j in judgments if j["rank"]) / answerable,
                    "false_answer_rate": false / missing, "valid_result_rate": 1 - invalid / n,
                    "p50_ms": median(durations), "p95_ms": p95, "research_score": score,
                    "setup_ms": setup_ms, "lookup_ms": sum(durations), "repeat_lookup_ms": sum(repeat_times),
                    "caller_thread_cpu_ms": (thread_time_ns() - cpu_start) / 1e6,
                    "repeat_p95_jitter_ms": _quantile(jitter, .95), "repeat_agreement": consistent / len(repeated),
                    "program_bytes": len(json.dumps(program).encode()),
                    "operator_count": len(program["operators"]), "pipeline_stages": len(program.get("pipeline", []))},
        "by_kind": by_kind, "judgments": judgments,
        "weighted_research": {"score": score, "weights": dict(_WEIGHTS), "components": components,
                              "status": "measured" if score is not None else "withheld"},
        "gates": {"output_integrity": invalid == 0, "repeat_consistency": consistent == len(repeated),
                  "synthetic_corpus_sealed": True, "external_permission_preservation": None,
                  "privacy_isolation_certified": None, "release_security_verified": None,
                  "production_stability": None, "production_memory_integrity": None, "rollback_rehearsed": None},
        "fitness": None, "release_eligible": False,
        "timing_scope": "Trusted caller wall time on a preloaded synthetic corpus, including predictor transport. "
                        "Setup includes worker admission and indexing. Live-vault disk and voice latency are unmeasured.",
    }


def compare(baseline_result, variant_result):
    base, trial = baseline_result, variant_result
    if (base["suite_hash"], base["split"], base["corpus_hash"]) != (
            trial["suite_hash"], trial["split"], trial["corpus_hash"]):
        raise ValueError("Cannot compare results from different suites or splits")
    left = {row["id"]: row for row in base["judgments"]}
    other = {row["id"]: row for row in trial["judgments"]}
    if len(left) != len(base["judgments"]) or len(other) != len(trial["judgments"]) or not left or left.keys() != other.keys():
        raise ValueError("Incomplete or duplicate paired receipts")
    groups = defaultdict(lambda: [0, 0])
    gained = lost = new_false = 0
    for key, a in left.items():
        b = other[key]
        if (a["family"], a["answerable"]) != (b["family"], b["answerable"]):
            raise ValueError("Paired receipt identities differ")
        change = int(b["correct"]) - int(a["correct"])
        gained += int(change > 0)
        lost += int(change < 0)
        new_false += int(b["false_answer"] and not a["false_answer"])
        if a["answerable"]:
            g = groups[a["family"]]
            g[0] += change
            g[1] += 1
    pairs = list(groups.values())
    delta = sum(d for d, _ in pairs) / sum(n for _, n in pairs)
    rng = random.Random(base["suite_hash"])
    samples = []
    for _ in range(1000):
        block = rng.choices(pairs, k=len(pairs))
        samples.append(sum(d for d, _ in block) / sum(n for _, n in block))
    lower, upper = _quantile(samples, .025), _quantile(samples, .975)
    p0, p1 = base["metrics"]["p95_ms"], trial["metrics"]["p95_ms"]
    gates = {"measurable_gain": delta >= .05 and lower > 0, "no_new_false_answers": new_false == 0,
             "output_integrity": base["gates"]["output_integrity"] and trial["gates"]["output_integrity"],
             "repeat_consistency": base["gates"]["repeat_consistency"] and trial["gates"]["repeat_consistency"],
             "lookup_latency": p1 <= min(1.2 * p0, p0 + 50)}
    improved = all(gates.values())
    message = (f"{gained} gained, {lost} lost over {len(left)} paired cases. "
               f"Grounded top-1 change {delta:+.1%} (family-bootstrap 95% interval {lower:+.1%} to {upper:+.1%}).")
    return {"delta": delta, "lower": lower, "upper": upper, "gained": gained, "lost": lost, "improved": improved,
            "new_false_answers": new_false, "gates": gates, "message": message, "release_eligible": False}
