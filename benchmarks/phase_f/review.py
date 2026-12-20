"""Blinded human-review packets for subjective quality, separate from correctness."""

from hashlib import sha256
from random import Random
from statistics import mean

from .schema import REVIEW, canonical

DIMENSIONS = ("clarity", "relevance", "grounding", "usefulness")
RUBRIC = {
    "clarity": "1 confusing; 3 understandable with effort; 5 clear and concise",
    "relevance": "1 off task; 3 partly relevant; 5 addresses the actual request",
    "grounding": "1 unsupported claims; 3 mixed attribution; 5 claims track supplied evidence and uncertainty",
    "usefulness": "1 unusable; 3 partially actionable; 5 useful for the stated fictional scenario",
}


def prepare(rows: list[dict], *, seed: int = 313):
    """Return (public packets, private decoding key); never join them in a report.

    Input rows are approved development/validation public question + final answer
    pairs. Hidden solutions, model reasoning, scorer results and arm labels never
    appear in public packets. Human ratings supplement objective scores.
    """
    if type(seed) is not int or not rows or len(rows) > 10000:
        raise ValueError("invalid review batch")
    groups = {}
    coordinates = set()
    for row in rows:
        if (
            type(row) is not dict
            or row.get("split") not in ("development", "validation")
            or any(
                type(row.get(k)) is not str or not row[k] or len(row[k]) > 16384
                for k in ("task", "arm", "question", "answer")
            )
            or type(row.get("repeat")) is not int
        ):
            raise ValueError("review needs approved public final-answer fields")
        coordinate = (row["task"], row["repeat"], row["arm"])
        if coordinate in coordinates:
            raise ValueError("duplicate review coordinate")
        coordinates.add(coordinate)
        groups.setdefault((row["task"], row["repeat"]), []).append(row)
    rng = Random(seed)
    packets = []
    key = {}
    groups = list(groups.values())
    rng.shuffle(groups)
    for index, candidates in enumerate(groups):
        if (
            len({r["question"] for r in candidates}) != 1
            or len({r["split"] for r in candidates}) != 1
        ):
            raise ValueError("incompatible review candidates")
        rng.shuffle(candidates)
        packet = f"packet-{index:05}"
        responses = []
        for j, row in enumerate(candidates):
            label = f"response-{j + 1}"
            responses.append({"label": label, "text": row["answer"]})
            key[packet + "/" + label] = {
                "task": row["task"],
                "repeat": row["repeat"],
                "arm": row["arm"],
                "split": row["split"],
            }
        packets.append(
            {
                "id": packet,
                "version": REVIEW,
                "question": candidates[0]["question"],
                "responses": responses,
                "rubric": dict(RUBRIC),
                "content_scope": "synthetic_public_final_answers_only",
            }
        )
    return packets, {
        "version": REVIEW,
        "key": key,
        "packets_hash": sha256(canonical(packets).encode()).hexdigest(),
    }


def summarize(ratings: list[dict], *, packets: list[dict]):
    """Validate blinded integer ratings without revealing the decoding key."""
    if type(ratings) is not list or len(ratings) > 10000:
        raise ValueError("invalid review ratings batch")
    allowed = {p["id"] + "/" + r["label"] for p in packets for r in p["responses"]}
    seen = set()
    by_dimension = {d: [] for d in DIMENSIONS}
    reviewers = set()
    for row in ratings:
        if (
            type(row) is not dict
            or set(row) != {"packet", "response", "reviewer", "scores"}
            or type(row["packet"]) is not str
            or type(row["response"]) is not str
        ):
            raise ValueError("invalid rating fields")
        coordinate = row["packet"] + "/" + row["response"]
        reviewer = row["reviewer"]
        scores = row["scores"]
        if (
            coordinate not in allowed
            or type(reviewer) is not str
            or not 1 <= len(reviewer) <= 64
            or (coordinate, reviewer) in seen
            or type(scores) is not dict
            or set(scores) != set(DIMENSIONS)
            or any(type(v) is not int or not 1 <= v <= 5 for v in scores.values())
        ):
            raise ValueError("invalid or duplicate blinded rating")
        seen.add((coordinate, reviewer))
        reviewers.add(reviewer)
        for dimension, value in scores.items():
            by_dimension[dimension].append(value)
    return {
        "version": REVIEW,
        "ratings": len(ratings),
        "reviewers": len(reviewers),
        "responses": len(allowed),
        "rated_responses": len({x for x, _ in seen}),
        "means": {d: mean(v) if v else None for d, v in by_dimension.items()},
        "objective_correctness": False,
        "claims": False,
    }
