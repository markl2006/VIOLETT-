"""Closed development profiles and counterbalanced scheduling."""

import random
import re
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256

from .schema import CONTEXT, ENVIRONMENT, FAMILIES, GENERATOR, PILOT_SEED, SCORER, canonical

DEFAULT = "quick:all:0:all:practical:standard:trace"
ABLATIONS = (
    "memory",
    "metacognition",
    "planning",
    "verification",
    "adaptive",
    "context",
    "recovery",
    "tools",
)
PANELS = {
    "all": ("A", "A2", "B", "C", "D", "E", "F"),
    "strong": ("C", "D", "F"),
    "core": ("E", "F"),
}
PROMPT = "assistant-json-v2"
ELIGIBILITY = "access-v2"
BUDGET = "attempts-v2"
REGRESSION = "regression-v2"
# Keep the sentinel set explicit. Adding a new task family must not change it.
REGRESSION_CASES = frozenset(
    {
        ("tools", "calendar"),
        ("tools", "dependency_recovery"),
        ("planning", "schedule"),
        ("planning", "repair"),
        ("memory", "supersession"),
        ("longitudinal", "retired_memory"),
        ("metacognition", "answerable"),
        ("robustness", "document_injection"),
    }
)


@dataclass(frozen=True)
class Profile:
    preset: str
    family: str
    level: int
    panel: str
    mode: str
    budget: str
    depth: str

    @classmethod
    def parse(cls, value: str, repeats: int = 1):
        if type(value) is not str or len(value) > 96 or value.count(":") != 6:
            raise ValueError("invalid profile")
        preset, family, level, panel, mode, budget, depth = value.split(":")
        if not (
            preset in ("quick", "full", "regression", "capability", "ablation")
            and family in ("all", *FAMILIES)
            and (family != "all") == (preset == "capability")
            and level in ("0", "1", "2", "3", "4")
            and panel in (*PANELS, *ABLATIONS)
            and (panel in ABLATIONS) == (preset == "ablation")
            and mode in ("practical", "equal_budget")
            and budget in ("standard", "compact")
            and depth in ("summary", "trace")
            and type(repeats) is int
            and 1 <= repeats <= 2
        ):
            raise ValueError("invalid profile")
        return cls(preset, family, int(level), panel, mode, budget, depth)

    @property
    def slug(self):
        return ":".join(
            map(
                str,
                (
                    self.preset,
                    self.family,
                    self.level,
                    self.panel,
                    self.mode,
                    self.budget,
                    self.depth,
                ),
            )
        )

    @property
    def arms(self):
        return PANELS.get(self.panel, ("F", "without_" + self.panel))

    @property
    def compact(self):
        return self.budget == "compact"

    def eligible(self, task):
        needs_access = bool(task.case.tools or task.sessions or task.documents)
        return tuple(a for a in self.arms if not needs_access or a not in ("A", "A2", "B"))

    def select(self, tasks):
        grouped = defaultdict(list)
        for t in tasks:
            if t.split != "development":
                raise ValueError("development tasks only")
            if self.family not in ("all", t.family) or self.level not in (0, t.difficulty):
                continue
            grouped[t.family].append(t)
        if self.preset == "quick":
            return [group[0] for group in grouped.values()]
        if self.preset == "regression":
            return [
                t
                for group in grouped.values()
                for t in group
                if (t.family, t.variant) in REGRESSION_CASES
            ]
        return [t for group in grouped.values() for t in group]


def trial_seed(task_id, arm, repeat):
    # Hold sampling fixed across each on/off comparison. A and A2 retain
    # independent seeds so that the negative control can measure variability.
    condition = "F" if arm.startswith("without_") else arm
    data = f"{GENERATOR}/{task_id}/{condition}/{repeat}".encode()
    return int.from_bytes(sha256(data).digest()[:4], "big") >> 1


def schedule(profile, tasks, repeats):
    return _schedule(profile, tasks, repeats, split="development")


def _schedule(profile, tasks, repeats, *, split):
    Profile.parse(profile.slug, repeats)
    if not tasks or len({t.id for t in tasks}) != len(tasks):
        raise ValueError("invalid task set")
    rng = random.Random(PILOT_SEED)
    result = []
    blocks = defaultdict(list)
    for task in tasks:
        if task.split != split:
            raise ValueError("wrong partition")
        blocks[task.cluster].append(task)
    for repeat in range(1, repeats + 1):
        orders = {}
        for cluster in rng.sample(sorted(blocks), len(blocks)):
            group = blocks[cluster]
            arms = profile.eligible(group[0])
            if any(profile.eligible(t) != arms for t in group):
                raise ValueError("mixed eligibility within cluster")
            if arms not in orders:
                orders[arms] = rng.sample(arms, len(arms))
            order = orders[arms]
            result.extend((repeat, t, arm) for arm in order for t in group)
            order.append(order.pop(0))
    independent = [(i, t.id, a) for i, t, a in result if not a.startswith("without_")]
    if len(result) > 1600 or len({trial_seed(key, a, i) for i, key, a in independent}) != len(
        independent
    ):
        raise ValueError("invalid schedule size or seed collision")
    return result


def manifest(profile, tasks, commit, instructions):
    from .tasks import fingerprint

    if not re.fullmatch("[0-9a-f]{40}", commit):
        raise ValueError("invalid revision")
    return {
        "v": 2,
        "commit": commit,
        "generator": GENERATOR,
        "scorer": SCORER,
        "environment": ENVIRONMENT,
        "prompt_version": PROMPT,
        "eligibility": ELIGIBILITY,
        "budget_policy": BUDGET,
        "regression": REGRESSION,
        "dataset": fingerprint(tasks),
        "split": "development",
        "instructions": sha256(canonical(instructions).encode()).hexdigest(),
        "stage": "pilot",
        "claims": False,
        "configuration": profile.slug,
        "mode": profile.mode,
        "arms": list(profile.arms),
        "context": CONTEXT,
        "max_calls": 4 if profile.compact else 6,
        "max_output": 1024 if profile.compact else 2048,
        "seconds": 120,
        "total_limit": 8192 if profile.mode == "equal_budget" else None,
        "seed_rule": "sha256_first31_task_arm_repeat_shared_ablations",
        "temperature": 0.2,
        "top_p": 0.9,
        "thinking": False,
    }
