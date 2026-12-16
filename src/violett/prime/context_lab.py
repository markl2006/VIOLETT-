"""Bounded synthetic context selection. No model, credentials, files or untrusted code."""

import json
import math
from dataclasses import asdict, dataclass

from .memory import Context, Note, assemble
from .retrieval_dataset import digest

VERSION = 1
CANDIDATES = ("pack_pairs", "unchanged", "single_record")
_GROUPS = 24


@dataclass(frozen=True)
class Observation:
    seed: int
    total: int
    failed: int
    case_id: str
    signal: str
    missing_source: str
    used_bytes: int
    budget: int
    dataset_digest: str


@dataclass(frozen=True)
class Evaluation:
    seed: int
    candidate: str
    total: int
    groups: int
    baseline: int
    assisted: int
    wins: int
    losses: int
    control_total: int
    control_losses: int
    overflows: int
    baseline_bytes: int
    assisted_bytes: int
    delta: float
    p_value: float
    passed: bool
    reason: str
    dataset_digest: str
    result_digest: str


@dataclass(frozen=True)
class Case:
    key: str
    group: str
    topic: str
    notes: tuple[Note, ...]
    budget: int
    required: tuple[str, ...]
    control: bool


def dataset(seed: int, *, held: bool) -> tuple[Case, ...]:
    """Each case starts with eligible records only. Synthetic labels stay with the scorer."""
    if type(seed) is not int or not 0 <= seed < 2**31:
        raise ValueError("Invalid seed")
    cases = []
    for index in range(_GROUPS if held else 4):
        group = f"{'held' if held else 'dev'}-{index}"
        nonce = digest((VERSION, seed, group))
        topic = "lot" + nonce[:6]
        before = Note("a", "fact", f"{topic} before {int(nonce[6:9], 16)} kg", nonce[9:19])
        after = Note("b", "fact", f"{topic} after {int(nonce[19:22], 16)} kg", nonce[22:32])
        repeat = Note("c", "fact", before.text, nonce[32:42])
        noise = Note("d", "fact", "Adjacent batch. " * 5, nonce[42:52])
        correction = Note("e", "fact", "Units are kg.", nonce[52:62], supersedes="old")
        tentative = Note("f", "fact", f"{topic} after 20 kg", "draft", inferred=True)
        pair = before.source, after.source
        # Some larger windows already fit all three records. Reordering is then unnecessary.
        roomy = int(nonce[-1], 16) < 5
        for label, notes, limit, needed, control in (
            ("repeat", (before, repeat, after), 225, pair, False),
            ("noise", (noise, after, before), 400 if roomy else 225, pair, False),
            ("ordered", (after, before, noise), 225, pair, True),
            ("corrected", (before, after, correction), 345, (*pair, correction.source), True),
            ("partial", (before, tentative, noise), 225, (before.source,), True),
        ):
            cases.append(Case(f"{group}-{label}", group, topic, notes, limit, needed, control))
    return tuple(cases)


def select(topic: str, notes: tuple[Note, ...], budget: int, candidate: str) -> Context:
    """The candidate sees the requested topic, records and byte ceiling only."""
    if candidate == "pack_pairs":
        chosen: list[Note] = []
        for field in ("before", "after"):
            for note in notes:
                if not note.inferred and note.text.startswith(f"{topic} {field} "):
                    chosen.append(note)
                    break
        notes = (*chosen, *(note for note in notes if note not in chosen))
    elif candidate == "single_record":
        notes = notes[:1]
    elif candidate != "unchanged":
        raise ValueError("Unknown context policy")
    return assemble(notes, (), (), budget)


def _manifest(cases: tuple[Case, ...]) -> str:
    return digest(["context", VERSION, [asdict(c) for c in cases]])


def _pack(c: Case, candidate: str) -> Context:
    return select(c.topic, c.notes, c.budget, candidate)


def observe(seed: int) -> Observation:
    cases = dataset(seed, held=False)
    misses = []
    for case in cases:
        result = _pack(case, "unchanged")
        absent = [s for s in case.required if s not in result.sources]
        if absent:
            misses.append((case, result, absent[0]))
    if not misses:
        return Observation(seed, len(cases), 0, "", "none", "", 0, 0, _manifest(cases))
    first, context, missing = misses[0]
    visible = [n.text for n in first.notes if n.source in context.sources]
    repeated = len(visible) > len(set(visible))
    return Observation(
        seed,
        len(cases),
        len(misses),
        first.key,
        "repeated_field" if repeated else "other",
        missing,
        len(context.text.encode()),
        first.budget,
        _manifest(cases),
    )


def _sign_test(changes: list[int]) -> float:
    up = sum(v > 0 for v in changes)
    down = sum(v < 0 for v in changes)
    n = up + down
    tail = sum(math.comb(n, k) for k in range(min(up, down) + 1))
    return round(min(1.0, 2 * tail / (1 << n)), 10)


def conclusion(delta: float, p: float, losses: int, controls: int, overflow: int) -> str:
    if controls:
        return "control_regression"
    if losses or overflow:
        return "regression"
    if delta <= 0:
        return "no_improvement"
    return "review" if delta >= 0.05 and p < 0.05 else "inconclusive"


def evaluate(seed: int, candidate: str) -> Evaluation:
    cases = dataset(seed, held=True)
    baseline = assisted = wins = losses = controls = regressions = overflow = 0
    left_bytes = right_bytes = 0
    changes: dict[str, int] = {}
    reports = []
    for c in cases:
        left, right = _pack(c, "unchanged"), _pack(c, candidate)
        old = set(c.required) <= set(left.sources)
        new = set(c.required) <= set(right.sources)
        baseline += old
        assisted += new
        wins += new and not old
        losses += old and not new
        controls += c.control
        regressions += c.control and old and not new
        left_bytes += len(left.text.encode())
        right_bytes += len(right.text.encode())
        overflow += len(right.text.encode()) > c.budget
        changes[c.group] = changes.get(c.group, 0) + new - old
        reports.append((c.key, left.text, right.text))
    gain = round((assisted - baseline) / len(cases), 8)
    p = _sign_test(list(changes.values()))
    reason = conclusion(gain, p, losses, regressions, overflow)
    return Evaluation(
        seed,
        candidate,
        len(cases),
        len(changes),
        baseline,
        assisted,
        wins,
        losses,
        controls,
        regressions,
        overflow,
        left_bytes,
        right_bytes,
        gain,
        p,
        reason == "review",
        reason,
        _manifest(cases),
        digest(reports),
    )


def verify(seed: int, candidate: str, evaluation: Evaluation) -> bool:
    """Independently inspect complete serialized records, ignoring claimed hit flags and IDs."""
    if type(evaluation) is not Evaluation or candidate not in CANDIDATES:
        return False
    cases = dataset(seed, held=True)
    hits: tuple[set[str], set[str]] = (set(), set())
    sizes = [0, 0]
    controls: set[str] = set()
    groups: dict[str, set[str]] = {}
    trace = []
    for case in cases:
        if case.control:
            controls.add(case.key)
        groups.setdefault(case.group, set()).add(case.key)
        before = assemble(case.notes, (), (), case.budget)
        after = select(case.topic, case.notes, case.budget, candidate)
        trace.append((case.key, before.text, after.text))
        originals = {n.source: n for n in case.notes}
        for i, packed in enumerate((before, after)):
            size = len(packed.text.encode())
            sizes[i] += size
            if size > case.budget:
                return False
            seen = set()
            for line in packed.text.splitlines():
                record = json.loads(line)
                source = record.get("source")
                if source not in originals or source in seen:
                    return False
                note = originals[source]
                expected = {
                    "source": source,
                    "kind": note.kind,
                    "text": note.text,
                    "status": "inferred" if note.inferred else "confirmed",
                }
                if note.supersedes:
                    expected["supersedes"] = note.supersedes
                if record != expected:
                    return False
                seen.add(source)
            if seen.issuperset(case.required):
                hits[i].add(case.key)
    old, new = hits
    lost = old - new
    gains = [len(ids & new) - len(ids & old) for ids in groups.values()]
    p = _sign_test(gains)
    delta = round(sum(gains) / len(cases), 8)
    reason = conclusion(delta, p, len(lost), len(lost & controls), 0)
    expected_score = Evaluation(
        seed,
        candidate,
        len(cases),
        len(groups),
        len(old),
        len(new),
        len(new - old),
        len(lost),
        len(controls),
        len(lost & controls),
        0,
        sizes[0],
        sizes[1],
        delta,
        p,
        not lost and delta >= 0.05 and p < 0.05,
        reason,
        _manifest(cases),
        digest(trace),
    )
    try:
        return digest(asdict(evaluation)) == digest(asdict(expected_score))
    except (ValueError, TypeError):
        return False
