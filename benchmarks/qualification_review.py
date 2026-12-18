"""Prepare blind human review of complete synthetic conversations and decode private ratings."""

import argparse
import json
from collections.abc import Sequence
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from random import SystemRandom
from secrets import token_hex
from statistics import median

from .local_models import Row
from .qualification_holdout import HELDOUT, THREADS
from .qualification_tasks import ARMS, TASKS

DIMENSIONS = ("continuity", "naturalness", "usefulness", "concision", "calibrated_uncertainty")


def _digest(value: object) -> str:
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def validate(report: Row) -> dict[tuple[str, int, str], Row]:
    """Refuse partial schedules, unknown prompt sets and duplicate trials, including old files."""
    tasks = {"baseline": TASKS, "heldout": HELDOUT}[report.get("suite", "baseline")]
    count = report["repeats"]
    if (
        report["complete"] is not True
        or type(count) is not int
        or not 1 <= count <= 5
        or report["prompts_sha256"] != _digest([asdict(t) for t in tasks])
    ):
        raise ValueError("Incomplete or unknown experiment")
    if report["scope"] not in ("injected", "live") or any(
        type(row["repeat"]) is not int for row in report["rows"]
    ):
        raise ValueError("Invalid experiment metadata")
    rows = {(r["arm"], r["repeat"], r["task"]): r for r in report["rows"]}
    expected = {(arm, i, task.name) for arm in ARMS for i in range(1, count + 1) for task in tasks}
    if rows.keys() != expected or len(rows) != len(report["rows"]):
        raise ValueError("Missing or duplicated trials")
    return rows


def blind(report: Row) -> tuple[list[Row], Row]:
    rows = validate(report)
    tasks = {t.name: t.prompt for t in (*TASKS, *HELDOUT)}
    packet: list[Row] = []
    mapping: Row = {}
    excluded = []
    for arm in ARMS:
        for i in range(1, report["repeats"] + 1):
            for group in THREADS:
                if (arm, i, group[0]) not in rows:
                    continue
                trials = [rows[arm, i, name] for name in group]
                label = {"arm": arm, "repeat": i, "thread": group[0]}
                if any(
                    r["status"] != "succeeded"
                    or not isinstance(r.get("review_text"), str)
                    or not r["review_text"].strip()
                    for r in trials
                ):
                    excluded.append(label)
                    continue
                transcript = [
                    {"user": tasks[r["task"]], "assistant": r["review_text"]} for r in trials
                ]
                code = token_hex(12)
                mapping[code] = {**label, "checksum": _digest(transcript)}
                packet.append(
                    {
                        "id": code,
                        "turns": transcript,
                        "ratings": dict.fromkeys(DIMENSIONS),
                        "comments": "",
                    }
                )
    SystemRandom().shuffle(packet)
    return packet, {"scope": report["scope"], "mapping": mapping, "excluded": excluded}


def score(key: Row, reviews: list[list[Row]]) -> Row:
    """Keep individual ratings and separate dimensions. Null means no rating."""
    mapping = key["mapping"]
    records: list[Row] = []
    for index, sheet in enumerate(reviews, start=1):
        if len(sheet) != len(mapping) or {r["id"] for r in sheet} != mapping.keys():
            raise ValueError("Missing, duplicate or foreign transcript")
        for item in sheet:
            label = mapping[item["id"]]
            ratings = item["ratings"]
            if (
                _digest(item["turns"]) != label["checksum"]
                or ratings.keys() != set(DIMENSIONS)
                or any(
                    v is not None and (type(v) is not int or not 1 <= v <= 5)
                    for v in ratings.values()
                )
            ):
                raise ValueError("Transcript changed or rating outside 1 to 5")
            records.append(
                {
                    "reviewer": index,
                    "arm": label["arm"],
                    "repeat": label["repeat"],
                    "thread": label["thread"],
                    "ratings": ratings,
                }
            )
    summaries: Row = {}
    for arm in ARMS:
        selected = [r["ratings"] for r in records if r["arm"] == arm]
        summaries[arm] = {}
        for dim in DIMENSIONS:
            values = [r[dim] for r in selected if r[dim] is not None]
            summaries[arm][dim] = {
                "median": median(values) if values else None,
                "rated": len(values),
                "eligible": len(selected),
            }
    return {
        "scope": key["scope"],
        "reviewers": len(reviews),
        "excluded": key["excluded"],
        "ratings": records,
        "by_arm": summaries,
    }


def _read(path: Path) -> Row:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise TypeError("Expected an object")
    return value


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export")
    export.add_argument("report", type=Path)
    export.add_argument("directory", type=Path)
    decode = commands.add_parser("score")
    decode.add_argument("key", type=Path)
    decode.add_argument("sheets", type=Path, nargs="+")
    args = parser.parse_args(argv)
    try:
        if args.command == "export":
            packet, key = blind(_read(args.report))
            args.directory.mkdir(mode=0o700)
            for name, data in (("private-key", key), ("review", packet)):
                with (args.directory / f"{name}.json").open("x", encoding="utf-8") as f:
                    json.dump(data, f, indent=2)
            print(json.dumps({"reviewable": len(packet), "excluded": len(key["excluded"])}))
        else:
            if len({p.resolve() for p in args.sheets}) != len(args.sheets):
                raise ValueError("Duplicate reviewer path")
            sheets = [json.loads(p.read_text(encoding="utf-8-sig")) for p in args.sheets]
            print(json.dumps(score(_read(args.key), sheets)))
    except (KeyError, TypeError, ValueError, AttributeError, OSError):
        parser.error("Check paths, complete report, unchanged transcripts and 1 to 5 ratings")


if __name__ == "__main__":
    main()
