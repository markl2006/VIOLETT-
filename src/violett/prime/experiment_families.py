"""Closed experiment registry shared by PRIME, the isolated worker and replay."""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TypeAlias

from . import context_lab, retrieval_lab

Observation: TypeAlias = retrieval_lab.Observation | context_lab.Observation
Evaluation: TypeAlias = retrieval_lab.Evaluation | context_lab.Evaluation
_DIGEST = re.compile("[a-f0-9]{64}")


@dataclass(frozen=True, kw_only=True)
class ExperimentFamily:
    """Only reviewed source code can register a family. The first candidate is primary."""

    name: str
    version: int
    title: str
    question: str
    criteria: str
    baseline: str
    rollback: str
    candidates: tuple[str, ...]
    hypotheses: Mapping[str, str]
    gap: str
    diagnose: Callable[[Observation], bool]
    observation: type[Observation]
    evaluation: type[Evaluation]
    observe: Callable[[int], Observation]
    evaluate: Callable[[int, str], Evaluation]
    verify: Callable[[int, str, Evaluation], bool]
    validate: Callable[[Observation | Evaluation], bool]

    def hypothesis(self, candidate: str) -> str:
        return self.hypotheses[candidate]

    def accepts(
        self, op: str, seed: int, candidate: str, value: Observation | Evaluation | bool
    ) -> bool:
        if op == "verify":
            return value is True and candidate in self.candidates
        if (
            not isinstance(value, (Observation, Evaluation))
            or type(value.seed) is not int
            or value.seed != seed
            or type(value.dataset_digest) is not str
            or not _DIGEST.fullmatch(value.dataset_digest)
            or type(value.total) is not int
            or not 0 < value.total <= 10000
        ):
            return False
        if op == "observe" and isinstance(value, Observation):
            return (
                type(value) is self.observation
                and type(value.failed) is int
                and 0 <= value.failed <= value.total
                and type(value.case_id) is str
                and bool(re.fullmatch("[a-z0-9_-]{0,96}", value.case_id))
                and self.validate(value)
            )
        if (
            op != "evaluate"
            or not isinstance(value, Evaluation)
            or type(value) is not self.evaluation
        ):
            return False
        return (
            value.candidate == candidate
            and candidate in self.candidates
            and type(value.passed) is bool
            and value.passed == (value.reason == "review")
            and type(value.result_digest) is str
            and bool(_DIGEST.fullmatch(value.result_digest))
            and all(
                type(i) is int and 0 <= i <= value.total
                for i in (
                    value.groups,
                    value.baseline,
                    value.assisted,
                    value.wins,
                    value.losses,
                    value.control_losses,
                    value.control_total,
                )
            )
            and value.assisted - value.baseline == value.wins - value.losses
            and value.losses <= value.baseline
            and value.wins <= value.total - value.baseline
            and value.control_losses <= min(value.control_total, value.losses)
            and type(value.p_value) in (int, float)
            and 0 <= value.p_value <= 1
            and type(value.delta) in (int, float)
            and value.delta == round((value.wins - value.losses) / value.total, 8)
            and self.validate(value)
        )


def _retrieval(value: Observation | Evaluation) -> bool:
    if isinstance(value, retrieval_lab.Observation):
        return (
            value.signal in ("inferred_first", "other", "none")
            and value.total == 24
            and type(value.inferred_wins) is int
            and 0 <= value.inferred_wins <= value.failed
            and type(value.expected_rank) is int
            and 0 <= value.expected_rank <= value.total
            and all(
                type(s) is str and re.fullmatch("[a-z0-9_-]{0,96}", s)
                for s in (value.expected, value.actual)
            )
        )
    return (
        isinstance(value, retrieval_lab.Evaluation)
        and (value.total, value.groups, value.control_total) == (144, 24, 96)
        and type(value.unsafe_moves) is int
        and 0 <= value.unsafe_moves <= value.total
        and all(type(n) in (int, float) for n in (value.lower, value.upper))
        and -1 <= value.lower <= value.delta <= value.upper <= 1
        and value.reason
        == retrieval_lab._decision(
            value.control_losses,
            value.losses,
            value.delta,
            value.lower,
            value.p_value,
            value.unsafe_moves,
        )
    )


def _context(value: Observation | Evaluation) -> bool:
    if isinstance(value, context_lab.Observation):
        return (
            value.signal in ("repeated_field", "other", "none")
            and value.total == 20
            and type(value.budget) is int
            and type(value.used_bytes) is int
            and 0 <= value.used_bytes <= value.budget <= 400
            and type(value.missing_source) is str
            and bool(re.fullmatch("[a-f0-9]{0,10}", value.missing_source))
        )
    return (
        isinstance(value, context_lab.Evaluation)
        and (value.total, value.groups, value.control_total) == (120, 24, 72)
        and type(value.overflows) is int
        and 0 <= value.overflows <= value.total
        and all(
            type(n) is int and 0 <= n <= value.total * 400
            for n in (value.baseline_bytes, value.assisted_bytes)
        )
        and value.reason
        == context_lab.conclusion(
            value.delta, value.p_value, value.losses, value.control_losses, value.overflows
        )
    )


RETRIEVAL = ExperimentFamily(
    name="retrieval",
    version=retrieval_lab.VERSION,
    title="Improve source retrieval on synthetic records",
    question="Can a ranking change recover missed synthetic sources without harming controls?",
    criteria="One held-out comparison against LocalSearch with sparse vectors. Require at least "
    "5 points gain, positive 95% topic interval, sign p < .05, no losses or unsafe swaps, "
    "and an independent replay. Stop after this test. No production access.",
    baseline="sparse_hybrid",
    rollback="keep_current_ranker",
    candidates=retrieval_lab.CANDIDATES,
    hypotheses=MappingProxyType(
        {
            "verified_first": "When an inference outranks its confirmed source, reranking by provenance will improve source retrieval.",
            "lexical_only": "Removing sparse semantic features will improve source retrieval.",
            "null": "Repeating the unchanged ranking will improve source retrieval.",
        }
    ),
    gap="tentative_record_above_source",
    diagnose=lambda result: (
        isinstance(result, retrieval_lab.Observation)
        and result.signal == "inferred_first"
        and result.inferred_wins >= 1
        and result.expected_rank >= 2
    ),
    observation=retrieval_lab.Observation,
    evaluation=retrieval_lab.Evaluation,
    observe=retrieval_lab.observe,
    evaluate=retrieval_lab.evaluate,
    verify=lambda seed, name, score: (
        isinstance(score, retrieval_lab.Evaluation) and retrieval_lab.verify(seed, name, score)
    ),
    validate=_retrieval,
)
CONTEXT = ExperimentFamily(
    name="context",
    version=context_lab.VERSION,
    title="Keep complete synthetic comparisons within a context budget",
    question="Can packing complementary records recover missing comparison evidence?",
    criteria="One held-out comparison against whole-record packing, with identical byte limits. "
    "Require at least 5 points gain, topic sign p < .05, zero losses or overflow and "
    "independent verification of serialized evidence. No deployment.",
    baseline="whole_records",
    rollback="keep_current_packing",
    candidates=context_lab.CANDIDATES,
    hypotheses=MappingProxyType(
        {
            "pack_pairs": "Packing one confirmed record per requested field first will preserve more complete comparisons.",
            "unchanged": "Using the existing packing order again will preserve more complete comparisons.",
            "single_record": "Keeping just the first record will preserve more complete comparisons.",
        }
    ),
    gap="repeated_field_displaced_evidence",
    diagnose=lambda result: (
        isinstance(result, context_lab.Observation)
        and result.signal == "repeated_field"
        and bool(result.missing_source)
        and result.used_bytes > 0
    ),
    observation=context_lab.Observation,
    evaluation=context_lab.Evaluation,
    observe=context_lab.observe,
    evaluate=context_lab.evaluate,
    verify=lambda seed, name, score: (
        isinstance(score, context_lab.Evaluation) and context_lab.verify(seed, name, score)
    ),
    validate=_context,
)

FAMILIES = MappingProxyType({f.name: f for f in (RETRIEVAL, CONTEXT)})
CANDIDATES = tuple(name for f in FAMILIES.values() for name in f.candidates)
if len(CANDIDATES) != len(set(CANDIDATES)) or any(
    set(f.candidates) != set(f.hypotheses) for f in FAMILIES.values()
):
    raise RuntimeError("Invalid experiment registration")


def family(name: str) -> ExperimentFamily:
    if type(name) is not str or name not in FAMILIES:
        raise ValueError("Unknown experiment family")
    return FAMILIES[name]
