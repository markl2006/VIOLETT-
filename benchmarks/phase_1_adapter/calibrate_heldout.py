"""Select a balanced, base-calibrated Phase 1 set on an idle Ollama host."""

import argparse
import asyncio
import json
import random
from pathlib import Path
from tempfile import TemporaryDirectory

from violett.prime.routing import ModelError

from . import evaluate as adapter
from . import generators

CALIBRATION_SEED = 811000
BASE_MODEL = "qwen3.5:9b"
ROOT = Path(__file__).resolve().parent
NAME = Path(adapter.HELDOUT_CALIBRATED_FIXTURES_DIR).name
QUOTA = 12
MAX_PER_FAMILY = 200


async def _select(provider, family, seed, seen):
    """Probe complete batches, retaining ordinary wrong answers before model errors."""
    passing, wrong, errors = [], [], []
    rng = random.Random(seed)
    attempted = 0
    batch = 0
    while attempted < MAX_PER_FAMILY:
        # After the initial 40/40/40 pool, target the missing side of the split.
        mix = {"easy": 1, "medium": 1, "hard": 1}
        if batch:
            mix = {"easy": 1} if len(passing) < QUOTA else {"hard": 1}
        size = min(120 if batch == 0 else 20, MAX_PER_FAMILY - attempted)
        pool = generators.generate(
            family,
            size,
            seed + batch,
            difficulty_mix=mix,
            exclude_dir=NAME,
        )
        batch += 1
        previous = attempted
        for row in pool:
            task = row["task"]
            if task in seen:
                continue
            seen.add(task)
            attempted += 1
            try:
                answer = await adapter._answer(provider, task)
            except ModelError:
                errors.append(row)
            else:
                (passing if adapter.score(answer, row["expected"]) else wrong).append(row)
        if min(len(passing), len(wrong) + len(errors)) >= QUOTA:
            break
        if attempted == previous:
            raise RuntimeError(f"No new {family} candidates. No fixtures written.")

    if min(len(passing), len(wrong) + len(errors)) < QUOTA:
        raise RuntimeError(
            f"{family}: need {QUOTA} passes and {QUOTA} failures, got "
            f"{len(passing)} passes and {len(wrong) + len(errors)} failures "
            f"({len(errors)} model errors) after {attempted} candidates. No fixtures written."
        )
    for group in (passing, wrong, errors):
        rng.shuffle(group)
    selected = passing[:QUOTA] + (wrong + errors)[:QUOTA]
    rng.shuffle(selected)
    fixtures = [
        {
            "id": f"calibrated-{family}-{i}",
            "family": family,
            "task": row["task"],
            "expected": row["expected"],
        }
        for i, row in enumerate(selected, 1)
    ]
    return fixtures, {
        "attempted": attempted,
        "passed": len(passing),
        "failed": len(wrong) + len(errors),
        "model_errors": len(errors),
        "selected_passed": QUOTA,
        "selected_failed": QUOTA,
        "selected_model_errors": max(0, QUOTA - len(wrong)),
    }


def _check_destination(directory, manifest, force):
    if directory.is_symlink() or manifest.is_symlink():
        raise ValueError("Refusing redirected calibration output")
    if (directory.exists() and not directory.is_dir()) or (
        manifest.exists() and not manifest.is_file()
    ):
        raise ValueError("Invalid calibration destination")
    if not force and (manifest.exists() or (directory.exists() and any(directory.iterdir()))):
        raise FileExistsError("Calibrated set already exists. Pass --force to replace it.")


def _publish(directory, path, fixtures, manifest, force):
    # Only swap in a complete set. A failed quota or failed inference never clears a prior run.
    with TemporaryDirectory(dir=directory.parent) as temp:
        stage = Path(temp) / NAME
        stage.mkdir()
        for fixture in fixtures:
            (stage / f"{fixture['id']}.json").write_text(
                json.dumps(fixture, indent=2) + "\n", encoding="utf-8"
            )
        new_manifest = Path(temp) / path.name
        new_manifest.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        _check_destination(directory, path, force)
        backup = Path(temp) / "previous"
        if directory.exists():
            directory.rename(backup)
        try:
            stage.rename(directory)
            new_manifest.replace(path)
        except OSError:
            if not stage.exists():
                directory.rename(stage)
            if backup.exists():
                backup.rename(directory)
            raise


async def calibrate(*, force=False, root=ROOT):
    directory = root / NAME
    path = root / f"{NAME}_manifest.json"
    _check_destination(directory, path, force)
    provider = adapter.benchmark_provider(BASE_MODEL)
    seen = generators.existing_tasks(exclude_dir=NAME)
    fixtures, counts = [], {}
    for i, family in enumerate(generators.FAMILIES):
        selected, stats = await _select(provider, family, CALIBRATION_SEED + i * 100, seen)
        fixtures.extend(selected)
        counts[family] = stats
        print(
            f"{family}: {stats['passed']} passed, {stats['failed']} failed "
            f"({stats['model_errors']} model errors). Selected {QUOTA} of each.",
            flush=True,
        )

    passed = sum(stats["selected_passed"] for stats in counts.values())
    manifest = {
        "seed": CALIBRATION_SEED,
        "generator_sha256": generators.generator_sha256(),
        "model": BASE_MODEL,
        "think": True,
        "num_ctx": adapter.CONTEXT,
        "num_predict": adapter._BUDGET.output_tokens,
        "families": counts,
        "n_fixtures": len(fixtures),
        "passed": passed,
        "failed": len(fixtures) - passed,
        "base_score": passed / len(fixtures),
    }
    _publish(directory, path, fixtures, manifest, force)
    print(f"Selected base score: {passed}/{len(fixtures)} = {manifest['base_score']:.0%}")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--force", action="store_true", help="Replace only the calibrated set and its manifest"
    )
    args = parser.parse_args()
    asyncio.run(calibrate(force=args.force))


if __name__ == "__main__":
    main()
