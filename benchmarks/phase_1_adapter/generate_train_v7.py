"""Write the reproducible v7 training fixtures and their separate gold explanations."""

import json
from hashlib import sha256
from pathlib import Path

if __package__:
    from . import generators
else:
    import generators

TRAIN_V7_SEED = 711000
# The v7 manifest records the original generator at d643231, before tools calibration
# changed. Replay its templates and preserve its provenance when reproducing v7.
V7_GENERATOR_SHA256 = "6271865e966d43784abb0496e658fdca465c571571057760d34d9be795477e32"
V7_CORPUS_SHA256 = "765aef93e1fad403c02b091192c26127f8f931a3181ab6571bed2d549b20febc"
PER_FAMILY = 150
DIRECTORY = "fixtures_train_v7"


def build():
    """Use the same exclusion set on first creation and on regeneration."""
    fixtures, traces = {}, {}
    seen = generators.existing_tasks(exclude_dir=DIRECTORY)
    for index, family in enumerate(generators.FAMILIES):
        candidates = generators.generate(
            family, PER_FAMILY, TRAIN_V7_SEED + index, exclude_dir=DIRECTORY, legacy_tools=True
        )
        for n, row in enumerate(candidates, 1):
            key = f"train-v7-{family}-{n}"
            if row["task"] in seen:
                raise ValueError(f"Duplicate fixture task for {key}")
            seen.add(row["task"])
            fixtures[key] = {
                "id": key,
                "family": family,
                "task": row["task"],
                "expected": row["expected"],
            }
            traces[key] = row["thinking"]
    corpus = json.dumps([fixtures, traces], sort_keys=True, separators=(",", ":")).encode()
    if sha256(corpus).hexdigest() != V7_CORPUS_SHA256:
        raise ValueError("Refusing to label changed fixtures or explanations as the v7 release")
    manifest = {
        "seed": TRAIN_V7_SEED,
        "generator_sha256": V7_GENERATOR_SHA256,
        "counts": dict.fromkeys(generators.FAMILIES, PER_FAMILY),
        "total": len(fixtures),
        "dedup_passed": True,
    }
    return fixtures, traces, manifest


def _write(path, data):
    if path.is_symlink():
        raise ValueError(f"Refusing redirected output: {path}")
    content = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    path.write_text(content, encoding="utf-8", newline="\n")


def write(root: Path = generators.ROOT):
    fixtures, traces, manifest = build()
    directory = root / DIRECTORY
    if directory.is_symlink() or directory.resolve() != directory.absolute():
        raise ValueError(f"Refusing redirected fixture directory: {directory}")
    directory.mkdir(exist_ok=True)
    if any(path.stem not in fixtures for path in directory.glob("*.json")):
        raise ValueError(f"Unexpected fixtures in {directory}")
    for key, fixture in fixtures.items():
        _write(directory / f"{key}.json", fixture)
    _write(root / f"{DIRECTORY}.thinking.json", traces)
    _write(root / f"{DIRECTORY}_manifest.json", manifest)
    return manifest


if __name__ == "__main__":
    print(json.dumps(write(), indent=2))
