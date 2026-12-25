"""Select a balanced, base-calibrated Phase 1 set on an idle Ollama host."""

import argparse
import asyncio
import json
import random
from hashlib import sha256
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
TOOLS_QUOTA = 6
MAX_PER_FAMILY = 200


def quota_for(family: str) -> int:
    """Number of passes and of misses to keep for this family."""
    return TOOLS_QUOTA if family == "tools" else QUOTA


def _stats(quota, passed, failed, errors):
    return {
        "quota": quota,
        "attempted": passed + failed,
        "passed": passed,
        "failed": failed,
        "model_errors": errors,
        "selected": 2 * quota,
        "selected_passed": quota,
        "selected_failed": quota,
        "selected_model_errors": max(0, quota - (failed - errors)),
    }


async def _select(provider, family, seed, seen):
    """Probe complete batches, retaining ordinary wrong answers before model errors."""
    quota = quota_for(family)
    passing, wrong, errors = [], [], []
    rng = random.Random(seed)
    attempted = 0
    batch = 0
    while attempted < MAX_PER_FAMILY:
        # After the initial 40/40/40 pool, target the missing side of the split.
        mix = {"easy": 1, "medium": 1, "hard": 1}
        if batch:
            mix = {"easy": 1} if len(passing) < quota else {"hard": 1}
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
        if min(len(passing), len(wrong) + len(errors)) >= quota:
            break
        if attempted == previous:
            raise RuntimeError(f"No new {family} candidates. No fixtures written.")

    if min(len(passing), len(wrong) + len(errors)) < quota:
        raise RuntimeError(
            f"{family}: need {quota} passes and {quota} failures, got "
            f"{len(passing)} passes and {len(wrong) + len(errors)} failures "
            f"({len(errors)} model errors) after {attempted} candidates. No fixtures written."
        )
    for group in (passing, wrong, errors):
        rng.shuffle(group)
    selected = passing[:quota] + (wrong + errors)[:quota]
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
    return fixtures, _stats(quota, len(passing), len(wrong) + len(errors), len(errors))


def _check_destination(directory, manifest, force):
    if directory.is_symlink() or manifest.is_symlink():
        raise ValueError("Refusing redirected calibration output")
    if (directory.exists() and not directory.is_dir()) or (
        manifest.exists() and not manifest.is_file()
    ):
        raise ValueError("Invalid calibration destination")
    caches = {directory / generators.cache_name(f) for f in generators.FAMILIES}
    if any(p.is_symlink() or (p.exists() and not p.is_file()) for p in caches):
        raise ValueError("Invalid calibration cache destination")
    if force:
        return
    entries = set(directory.iterdir()) if directory.exists() else set()
    if manifest.exists():
        # A completed calibration may be replayed from cache, never silently replaced.
        if entries & caches:
            return
    elif entries <= caches:
        return
    raise FileExistsError("Calibrated set already exists. Pass --force to replace it.")


def _read_cache(path, family, profile, seen):
    """Validate all cached selections before spending another model call."""
    quota = quota_for(family)
    try:
        data = json.loads(path.read_bytes())
        rows, stats = data["fixtures"], data["stats"]
        if data["profile"] != profile or not isinstance(rows, list) or len(rows) != 2 * quota:
            raise ValueError
        for i, row in enumerate(rows, 1):
            if (
                not isinstance(row, dict)
                or row.keys() != {"id", "family", "task", "expected"}
                or not all(isinstance(v, str) and v.strip() for v in row.values())
                or row["id"] != f"calibrated-{family}-{i}"
                or row["family"] != family
                or row["task"] in seen
            ):
                raise ValueError
            seen.add(row["task"])
        passed, failed, errors = stats["passed"], stats["failed"], stats["model_errors"]
        if (
            any(type(n) is not int or n < 0 for n in stats.values())
            or passed + failed > MAX_PER_FAMILY
            or min(passed, failed) < quota
            or errors > failed
            or stats != _stats(quota, passed, failed, errors)
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Invalid or stale {path.name}. Remove it or pass --force.") from exc
    return data


def _write_cache(path, data):
    # Keep a process interruption from turning a half-written file into a checkpoint.
    with TemporaryDirectory(dir=path.parent.parent) as temp:
        staged = Path(temp) / path.name
        staged.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        staged.replace(path)


def _publication_id(directory, manifest):
    """Bind an interrupted --force replacement to the unchanged previous publication."""
    digest = sha256(manifest.read_bytes())
    caches = {generators.cache_name(family) for family in generators.FAMILIES}
    for path in sorted(directory.iterdir()):
        if path.name in caches:
            continue
        if path.is_symlink() or not path.is_file():
            raise ValueError("Unexpected entry in calibrated set")
        digest.update(path.name.encode())
        digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def _publish(directory, path, selections, manifest, force, replacing):
    # Only swap in a complete set. A failed quota or failed inference never clears a prior run.
    _check_destination(directory, path, force)
    if replacing:
        if not path.exists() or _publication_id(directory, path) != replacing:
            raise FileExistsError("The previous calibration changed during replacement.")
    elif path.exists():
        expected = {row["id"]: row for group in selections.values() for row in group["fixtures"]}
        published = adapter.calibrated_paths(directory)
        if (
            json.loads(path.read_bytes()) != manifest
            or {p.stem for p in published} != expected.keys()
            or any(
                p.is_symlink() or not p.is_file() or json.loads(p.read_bytes()) != expected[p.stem]
                for p in published
            )
        ):
            raise FileExistsError(
                "Published calibration differs from cache. Pass --force to replace it."
            )
        return
    with TemporaryDirectory(dir=directory.parent) as temp:
        stage = Path(temp) / NAME
        stage.mkdir()
        for family, data in selections.items():
            cache = stage / generators.cache_name(family)
            data.pop("replacing", None)
            cache.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            for fixture in data["fixtures"]:
                (stage / f"{fixture['id']}.json").write_text(
                    json.dumps(fixture, indent=2) + "\n", encoding="utf-8"
                )
        new_manifest = Path(temp) / path.name
        new_manifest.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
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
    directory.mkdir(exist_ok=True)
    profile = {
        "seed": CALIBRATION_SEED,
        "generator_sha256": generators.generator_sha256(),
        "model": BASE_MODEL,
        "think": True,
        "num_ctx": adapter.CONTEXT,
        "num_predict": adapter._BUDGET.output_tokens,
    }
    seen = generators.existing_tasks(exclude_dir=NAME)
    selections = {}
    replacing = _publication_id(directory, path) if force and path.exists() else None
    for family in generators.FAMILIES:
        cache = directory / generators.cache_name(family)
        if force:
            # A stopped forced run must not mix new results with old checkpoints.
            cache.unlink(missing_ok=True)
        elif cache.exists():
            selections[family] = _read_cache(cache, family, profile, seen)
    if selections:
        replacing = next(iter(selections.values())).get("replacing")
        if any(data.get("replacing") != replacing for data in selections.values()) or (
            replacing and (not path.exists() or _publication_id(directory, path) != replacing)
        ):
            raise ValueError(
                "Calibration checkpoints refer to a different publication. Pass --force."
            )

    provider = None
    for i, family in enumerate(generators.FAMILIES):
        quota = quota_for(family)
        cached = family in selections
        if not cached:
            if provider is None:
                provider = adapter.benchmark_provider(BASE_MODEL)
            selected, stats = await _select(provider, family, CALIBRATION_SEED + i * 100, seen)
            data = {"profile": profile, "fixtures": selected, "stats": stats}
            if replacing:
                data["replacing"] = replacing
            _write_cache(directory / generators.cache_name(family), data)
            selections[family] = data
        stats = selections[family]["stats"]
        print(
            f"{family}{' (cached)' if cached else ''}: "
            f"{stats['passed']} passed, {stats['failed']} failed "
            f"({stats['model_errors']} model errors). Selected {quota} of each.",
            flush=True,
        )

    counts = {family: selections[family]["stats"] for family in generators.FAMILIES}
    total = sum(len(data["fixtures"]) for data in selections.values())
    passed = sum(stats["selected_passed"] for stats in counts.values())
    manifest = {
        **profile,
        "families": counts,
        "n_fixtures": total,
        "passed": passed,
        "failed": total - passed,
        "base_score": passed / total,
    }
    _publish(directory, path, selections, manifest, force, replacing)
    print(f"Selected base score: {passed}/{total} = {manifest['base_score']:.0%}")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--force", action="store_true", help="Discard family caches and re-probe every family"
    )
    args = parser.parse_args()
    asyncio.run(calibrate(force=args.force))


if __name__ == "__main__":
    main()
