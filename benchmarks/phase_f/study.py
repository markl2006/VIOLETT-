"""Custodian interface. There is no request field, Lab preset or importer for this.

The custodian approves an immutable registration before handing a *synthetic*
corpus to a trusted local research host. No final questions or answers ship here.
"""

import re
import sys
from collections import Counter
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256

from violett.prime.ollama import OllamaProvider

from .adapters import INSTRUCTIONS
from .evaluate import _conduct
from .protocol import Profile, _schedule, manifest
from .schema import GENERATOR, MAX_CALLS, MAX_OUTPUT, MAX_SECONDS, SCORER, canonical
from .statistics import AA_MARGIN, AA_MIN
from .tasks import fingerprint, generate, validate

REPEATS = 2


def _identity(task):
    """Compare public inputs without IDs, answer keys, or partition labels."""
    return canonical([asdict(task.observe()), task.case.state, task.sessions, task.documents])


def registration(*, commit, model, digest, mode, split, dataset, minimum_clusters):
    """Commit to the revision, hardware approval, primary comparison and corpus digest."""
    if (
        split not in ("validation", "heldout")
        or mode not in ("practical", "equal_budget")
        or type(minimum_clusters) is not int
        or minimum_clusters < AA_MIN
        or model not in ("qwen3.5:9b", "qwen3.5:9b-q4_K_M")
        or any(type(h) is not str or not re.fullmatch("[0-9a-f]{64}", h) for h in (dataset, digest))
        or type(commit) is not str
        or not re.fullmatch("[0-9a-f]{40}", commit)
    ):
        raise ValueError("invalid registration")
    return {
        "v": 1,
        "commit": commit,
        "model": model,
        "digest": digest,
        "mode": mode,
        "split": split,
        "generator": GENERATOR,
        "scorer": SCORER,
        "dataset": dataset,
        "minimum_clusters": minimum_clusters,
        "primary": "D",
        "repeats": REPEATS,
        "margin": AA_MARGIN,
        "aa_clusters": AA_MIN,
        "instructions": sha256(canonical(INSTRUCTIONS).encode()).hexdigest(),
    }


def prepare_registered(lock, tasks, *, commit, model, digest):
    if type(lock) is not dict or type(tasks) not in (list, tuple) or len(tasks) != 140:
        raise ValueError("invalid study")
    tasks = deepcopy(tasks)
    split = lock.get("split")
    expected = registration(
        commit=commit,
        model=model,
        digest=digest,
        mode=lock.get("mode"),
        split=split,
        dataset=fingerprint(tasks),
        minimum_clusters=lock.get("minimum_clusters"),
    )
    if canonical(expected) != canonical(lock):
        raise ValueError("registration mismatch")
    development = generate()
    validation = generate("validation")
    if split == "validation" and fingerprint(validation) != lock["dataset"]:
        raise ValueError("unregistered validation partition")
    forbidden = development if split == "validation" else [*development, *validation]

    def strata(items):
        return Counter((t.family, t.difficulty, t.variant) for t in items)

    if (
        strata(tasks) != strata(development)
        or any(
            (t.split, t.generator, t.scorer, t.seconds, t.max_calls, t.max_output)
            != (split, GENERATOR, SCORER, MAX_SECONDS, MAX_CALLS, MAX_OUTPUT)
            or not re.fullmatch("[a-z0-9-]{1,32}", t.cluster)
            for t in tasks
        )
        or set(map(_identity, tasks)).intersection(map(_identity, forbidden))
        or validate(tasks)
    ):
        raise ValueError("failed independent corpus checks")
    profile = Profile.parse(f"full:all:0:all:{lock['mode']}:standard:trace", REPEATS)
    method = manifest(profile, tasks, commit, INSTRUCTIONS)
    method.update(
        split=split,
        stage="validation" if split == "validation" else "final",
        registration=sha256(canonical(lock).encode()).hexdigest(),
    )
    plan = _schedule(profile, tasks, REPEATS, split=split)
    if split == "heldout":
        primary = {t.cluster for _, t, a in plan if a == "D" and t.family != "robustness"}
        controls = {t.cluster for _, t, a in plan if a == "A" and t.family != "robustness"}
        if len(primary) < lock["minimum_clusters"] or len(controls) < AA_MIN:
            raise ValueError("insufficient independent scenarios")
    return profile, method, plan


def assessment(summary, minimum_clusters):
    """Decision rule for a completed, registered batch. Always requires independent review."""
    estimate = summary["contrasts"]["D"]
    if (
        not summary["aa_ok"]
        or summary["missing"]
        or summary["unknown_outcomes"]
        or any(
            summary["integrity"].get(arm) is not True
            for arm in ("A", "A2", "B", "C", "D", "E", "F")
        )
        or not estimate["valid"]
        or estimate["clusters"] < max(AA_MIN, minimum_clusters)
        or estimate["adjusted_p"] is None
        or estimate["low"] is None
        or estimate["high"] is None
        or estimate["low"] >= estimate["high"]
    ):
        return "withheld"
    if estimate["adjusted_p"] < 0.05:
        if estimate["low"] > AA_MARGIN:
            return "positive"
        if estimate["high"] < -AA_MARGIN:
            return "negative"
    if -AA_MARGIN < estimate["low"] and estimate["high"] < AA_MARGIN:
        return "within_margin"
    return "inconclusive"


async def run_registered(config, lock, tasks):
    """Explicit Windows-only host call for one preapproved job. Never launched by Lab."""
    if sys.platform != "win32":
        raise ValueError("requires approved Windows host")
    from lab_agent.supervisor import verify_checkout

    verify_checkout(config)
    profile, method, plan = prepare_registered(
        lock, tasks, commit=config.commit, model=config.model, digest=config.digest
    )
    provider = OllamaProvider("http://127.0.0.1:11434", config.model, context=8192)
    result = await _conduct(
        provider,
        config.digest,
        live=True,
        repeats=REPEATS,
        sample=None,
        memory=None,
        prepared=(profile, method, plan),
    )
    verify_checkout(config)
    if method["stage"] == "final":
        result["review"] = assessment(result["summary"], lock["minimum_clusters"])
    return result
