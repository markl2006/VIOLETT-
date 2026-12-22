"""Check the eight planning labels by solving the scheduling constraints."""

import json
from itertools import pairwise, permutations
from pathlib import Path

import pytest

FIXTURES = Path(__file__).resolve().parents[1] / "benchmarks/phase_1_adapter/fixtures_train_v4"


def expected(number):
    path = FIXTURES / f"train-v4-planning-{number}.json"
    return json.loads(path.read_text(encoding="utf-8"))["expected"]


def mill_schedule(order):
    # Minutes since 10:00. The only permitted pause is 15 through 20.
    now = 0
    for job in order:
        if now == 15:
            now = 20
        if job == "R" and now < 5:
            return False
        end = now + {"A": 6, "F": 8, "R": 9, "W": 13}[job]
        if now < 15 < end or (job == "F" and end > 30):
            return False
        now = end
    return True


def lane_schedule(order):
    # Each consecutive pair denotes one heat, with red at the even index.
    i = order.index
    return (
        i("N") % 2 == 0
        and i("P") == i("N") + 2
        and i("K") // 2 == i("W") // 2
        and i("K") % 2 == i("S") % 2
        and max(i("H"), i("W")) // 2 < i("S") // 2
    )


@pytest.mark.parametrize(
    ("number", "symbols", "valid"),
    [
        (1, "QRTU", lambda s: "RUT" in s and s[2] != "U"),
        (
            2,
            "GKMT",
            lambda s: (
                "MG" in s
                and s.index("G") in (1, 3)
                and s.index("K") in (0, 1)
                and s.index("T") in (0, 3)
            ),
        ),
        (
            3,
            "CLSTY",
            lambda s: (
                "LC" in s
                and s.index("Y") < s.index("C") < s.index("S")
                and s.index("T") < s.index("S")
                and abs(s.index("Y") - s.index("T")) > 1
            ),
        ),
        (4, "AFRW", mill_schedule),
        (7, "HKNPSW", lane_schedule),
        (
            8,
            "13468",
            lambda s: (
                s.index("1") < s.index("3") < s.index("4")
                and all(abs(int(a) - int(b)) >= 3 for a, b in pairwise(s))
            ),
        ),
    ],
)
def test_only_one_feasible_schedule(number, symbols, valid):
    orders = ("".join(p) for p in permutations(symbols))
    solutions = [s for s in orders if valid(s)]
    if number == 7:
        solutions = [f"{s[:2]}-{s[2:4]}-{s[4:]}" for s in solutions]
    assert solutions == [expected(number)]


def test_latest_ferry():
    # Minutes since 07:00.
    feasible = [
        ferry
        for ferry in (25, 45, 65, 85)
        if any(
            ferry + 14 + 8 + 4 <= shuttle and shuttle + 23 <= 123 for shuttle in (58, 78, 98, 118)
        )
    ]
    latest = max(feasible)
    assert expected(5) == f"{7 + latest // 60:02d}:{latest % 60:02d}"


def test_earliest_technician_finish():
    # For each possible order start each task as soon as its constraints permit.
    finishes = []
    for order in permutations("ABC"):
        if order.index("C") < order.index("A"):
            continue
        now = 10
        ready = {"A": 10, "B": 21}
        for task in order:
            now = max(now, ready[task]) + {"A": 8, "B": 12, "C": 11}[task]
            if task == "A":
                ready["C"] = now + 9
        finishes.append(now)
    assert expected(6) == f"09:{min(finishes):02d}"
