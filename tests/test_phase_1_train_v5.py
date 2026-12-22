"""Solve the v5 planning and selected multi-step reasoning exercises independently."""

import json
from itertools import combinations, pairwise, permutations
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "benchmarks/phase_1_adapter/fixtures_train_v5"


def expected(number, family="planning"):
    path = FIXTURES / f"train-v5-{family}-{number}.json"
    return json.loads(path.read_text(encoding="utf-8"))["expected"]


def check_optimum(number, costs):
    best = min(costs.values())
    assert [s for s, cost in costs.items() if cost == best] == [expected(number)]


def check_order(number, letters, valid):
    assert ["".join(s) for s in permutations(letters) if valid(s.index)] == [expected(number)]


def test_parade():
    check_order(
        1,
        "BJLV",
        lambda i: (
            i("J") < i("B") < i("L") and abs(i("B") - i("V")) == 1 and abs(i("J") - i("V")) > 1
        ),
    )


def test_panels():
    check_order(
        2,
        "CFHST",
        lambda i: (
            i("C") + i("T") == 2 * i("H")
            and abs(i("C") - i("H")) > 1
            and i("F") > i("H")
            and abs(i("T") - i("S")) > 1
        ),
    )


def test_acts():
    # Sum of one-based positions is 7, so the zero-based indices sum to 5.
    check_order(
        3,
        "AEIOUY",
        lambda i: (
            i("A") + i("U") == 5
            and abs(i("O") - i("Y")) == 3
            and i("I") == i("E") + 1
            and i("Y") < i("U")
            and i("O") < i("E")
        ),
    )


def test_circular_table():
    check_order(
        11,
        "FHLNPR",
        lambda i: (
            i("H") == 0
            and i("R") == 1
            and i("N") == i("F") + 1
            and abs(i("L") - i("P")) == 3
            and i("P") not in (1, 5)
        ),
    )


def test_opening_time():
    rehearsal_end = max(8 + 13, 15 + 9) + 6
    hour, minute = divmod(17 * 60 + 46 + max(rehearsal_end, 28), 60)
    assert expected(4) == f"{hour:02d}:{minute:02d}"


def test_mixing_slack():
    assert expected(5) == str(max(delay for delay in range(23) if delay + 14 <= 17 + 5))


def routes(start, middle, end):
    for count in range(len(middle) + 1):
        for stops in permutations(middle, count):
            yield start + "".join(stops) + end


def test_minimum_longest_cable():
    links = {"AB": 2, "BD": 8, "AC": 5, "CE": 4, "ED": 3, "AE": 6, "BC": 7}
    links.update({k[::-1]: v for k, v in links.items()})
    check_optimum(
        6,
        {
            path: max(links[a + b] for a, b in pairwise(path))
            for path in routes("A", "BCE", "D")
            if all(a + b in links for a, b in pairwise(path))
        },
    )


def test_robot_commands():
    blocked = {(0, 1), (2, 0), (2, 2)}
    valid = []
    for steps in set(permutations("EEENN")):
        cells = {(steps[:i].count("E"), steps[:i].count("N")) for i in range(1, 6)}
        if cells.isdisjoint(blocked):
            valid.append("".join(steps))
    assert valid == [expected(7)]


def test_contractor_assignment():
    bids = [(2, 3, 9), (3, 6, 4), (4, 7, 6)]
    check_optimum(
        8,
        {
            "".join("XYZ"[i] for i in order): sum(bids[j][i] for j, i in enumerate(order))
            for order in permutations(range(3))
        },
    )


def test_printer_balance():
    durations = {"B": 10, "G": 9, "K": 7, "L": 6, "M": 4}
    costs = {}
    for n in range(4):
        for group in combinations("KLM", n):
            first = "B" + "".join(group)
            minutes = sum(durations[j] for j in first)
            costs[first] = max(minutes, sum(durations.values()) - minutes)
    check_optimum(9, costs)


def test_required_stop():
    times = {"SM": 2, "SH": 7, "MH": 2, "MD": 1, "HT": 3, "TD": 2, "HD": 6}
    check_optimum(
        10,
        {
            path: sum(times[a + b] for a, b in pairwise(path))
            for path in routes("S", "MHT", "D")
            if "H" in path and all(a + b in times for a, b in pairwise(path))
        },
    )


def test_highest_fee():
    events = {
        "A": (9, 11, 6),
        "B": (9, 13, 10),
        "C": (11, 14, 8),
        "D": (13, 15, 5),
        "E": (14, 17, 8),
        "F": (15, 17, 6),
    }
    check_optimum(
        12,
        {
            "".join(group): -sum(events[j][2] for j in group)
            for n in range(1, len(events) + 1)
            for group in combinations(events, n)
            if all(events[a][1] <= events[b][0] for a, b in pairwise(group))
        },
    )


def test_exactly_two_signs_true():
    solutions = [
        f"{p}{q}{r}" for p, q, r in permutations((2, 4, 6)) if sum((p == 6, q == 2 * r, r > p)) == 2
    ]
    assert solutions == [expected(4, "reasoning")]


def test_simultaneous_lamp_changes():
    lamps = [1, 0, 0, 1, 0]
    for _ in range(2):
        padded = [0, *lamps, 0]
        lamps = [left ^ right for left, right in zip(padded[:-2], padded[2:], strict=True)]
    assert "".join(map(str, lamps)) == expected(8, "reasoning")


def test_simultaneous_counter_changes():
    a, b = 3, 11
    for _ in range(3):
        a, b = b - 2, 2 * a
    assert f"{a}:{b}" == expected(9, "reasoning")


def test_badge_exclusions():
    valid = [
        badge
        for badge in combinations("ABCDE", 3)
        if set(badge) & {"A", "E"} and not {"B", "D"}.issubset(badge)
    ]
    assert str(len(valid)) == expected(10, "reasoning")


def test_insert_into_original_gaps_only():
    row = "BRR"
    for _ in range(2):
        row = "".join(a + ("B" if a == b else "R") for a, b in pairwise(row)) + row[-1]
    assert row == expected(12, "reasoning")
