"""Compare the locally approved model pair on the calibrated Phase 1 set."""

import argparse
import asyncio
import os
import sys
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = ROOT / "runtime" / "phase_1_adapter_calibrated.json"

# The Windows checkout keeps both packages outside the importable repo root.
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "services/lab-agent")]
try:
    from lab_agent.adapter_preflight import approved_pair
    from lab_agent.contracts import FAMILIES, Config, Fault, check_artifact, decode, encode, utc
    from lab_agent.phase_1_adapter import _compare
    from lab_agent.supervisor import verify_checkout

    from violett.prime.routing import ModelError

    from . import evaluate as adapter
    from .calibrate_heldout import quota_for
finally:
    del sys.path[:2]


def _fingerprint(directory: Path) -> str:
    """Only accept a complete local calibration with one distinct prompt per ID."""
    expected = {
        f"calibrated-{family}-{n}": family
        for family in FAMILIES
        for n in range(1, 2 * quota_for(family) + 1)
    }
    paths = adapter.calibrated_paths(directory)
    if directory.resolve() != directory or {p.stem for p in paths} != expected.keys():
        raise ValueError(
            f"Run calibrate_heldout first. Expected {len(expected)} calibrated fixtures."
        )
    tasks = set()
    digest = sha256()
    for path in paths:
        if path.is_symlink() or not path.is_file():
            raise ValueError("Refusing a redirected calibrated fixture")
        row = decode(path.read_bytes())
        if (
            row.keys() != {"id", "family", "task", "expected"}
            or row["id"] != path.stem
            or row["family"] != expected[path.stem]
            or not all(isinstance(v, str) and v.strip() for v in row.values())
            or row["task"] in tasks
        ):
            raise ValueError(f"Invalid calibrated fixture {path.name}")
        tasks.add(row["task"])
        digest.update(encode([row["id"], row["family"], row["task"], row["expected"]]).encode())
    return digest.hexdigest()


async def evaluate(approval: Path, output: Path = DEFAULT_OUTPUT) -> dict:
    directory = adapter.fixture_path(adapter.HELDOUT_CALIBRATED_FIXTURES_DIR)
    target = output.resolve()
    if (
        target == approval.resolve()
        or target.name.lower() == "approval.json"
        or any(
            p.name.lower().startswith("fixtures")
            for p in target.parents
            if p.parent == directory.parent
        )
    ):
        raise ValueError("Choose a report path outside the approval and fixture directories")
    if output.exists() or output.is_symlink():
        raise FileExistsError("Choose a new --output path. The report already exists.")

    approved = Config(**decode(approval.read_bytes()))
    pins = approved_pair(approved)
    verify_checkout(approved)
    fingerprint = _fingerprint(directory)
    config = {
        "baseline_model": approved.model,
        "candidate_model": approved.candidate_model,
        "fixtures_dir": adapter.HELDOUT_CALIBRATED_FIXTURES_DIR,
    }
    checks = {}
    started = utc()
    report = await _compare(adapter.benchmark_provider(approved.model), config, pins, checks)
    verify_checkout(approved)
    if (
        Config(**decode(approval.read_bytes())) != approved
        or _fingerprint(directory) != fingerprint
    ):
        raise ValueError("Approval or calibrated fixtures changed during evaluation")
    report.update(
        scope="live",
        platform=sys.platform,
        utc=started,
        commit=approved.commit,
        fixtures_sha256=fingerprint,
        checks=checks,
        complete=True,
    )
    check_artifact(report, True, gate_report=True)
    payload = encode(report)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8") as stream:
        stream.write(payload + "\n")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approval", type=Path, help="Path to the Windows Agent approval.json")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="New report path")
    args = parser.parse_args(argv)
    if args.approval is None:
        if not os.environ.get("LOCALAPPDATA"):
            parser.error("Supply --approval when LOCALAPPDATA is unavailable")
        args.approval = Path(os.environ["LOCALAPPDATA"]) / "VIOLETT" / "LabAgent" / "approval.json"
    try:
        report = asyncio.run(evaluate(args.approval, args.output))
    except (Fault, ModelError) as exc:
        parser.error(exc.code)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    result = report["result"]
    print(
        f"{result['n_fixtures']} pairs, baseline {result['score_baseline']:.1%}, "
        f"candidate {result['score_candidate']:.1%}, delta {result['delta']:+.3f}, "
        f"p={result['p_value']:.4f}, passed={result['passed']}. Report saved to {args.output}"
    )


if __name__ == "__main__":
    main()
