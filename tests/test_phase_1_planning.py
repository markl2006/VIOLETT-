"""Enumerate the valid orders independently of the new planning answer keys."""

import json
from itertools import permutations
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "benchmarks/phase_1_adapter"


@pytest.mark.parametrize(
    ("fixture", "symbols", "valid"),
    [
        (
            "train-v3-planning-1",
            "GHR",
            lambda i: abs(i("H") - i("R")) == 1 and i("G") > i("H") and i("R") != 0,
        ),
        (
            "train-v3-planning-2",
            "LPTV",
            lambda i: abs(i("T") - i("L")) == 2 and i("P") < i("V") and abs(i("P") - i("T")) > 1,
        ),
        (
            "train-v3-planning-3",
            "2479",
            lambda i: abs(i("2") - i("4")) == 2 and i("9") == i("2") + 1 and i("4") in (1, 2),
        ),
        (
            "train-v3-planning-4",
            "WXYZ",
            lambda i: {i("W"), i("Y")} == {1, 2} and i("X") == i("Y") + 1,
        ),
        (
            "train-v3-planning-5",
            "AMRS",
            lambda i: (
                abs(i("A") - i("R")) == abs(i("S") - i("R")) == 1
                and abs(i("M") - i("A")) > 1
                and i("S") < i("M")
            ),
        ),
        (
            "train-v3-planning-6",
            "BDFJQ",
            lambda i: i("D") == i("J") + 1 and i("F") == i("B") + 3 and i("Q") < i("D"),
        ),
        (
            "train-v3-planning-7",
            "CDHPS",
            lambda i: (
                i("S") in (0, 4)
                and i("H") == i("C") + 2
                and i("P") < i("D") < i("H")
                and abs(i("P") - i("S")) > 1
            ),
        ),
        (
            "train-v3-planning-8",
            "ACDFMP",
            lambda i: (
                i("A") == i("C") + 1
                and i("M") == i("F") + 1
                and i("P") == 3
                and i("D") < i("F")
                and abs(i("C") - i("D")) == 2
            ),
        ),
        (
            "heldout-ext-planning-1",
            "MFRS",
            lambda i: i("S") == i("F") + 1 and i("M") < i("S") and i("R") > i("F"),
        ),
        (
            "heldout-ext-planning-3",
            "LNKPT",
            lambda i: (
                abs(i("L") - i("T")) == 2
                and i("P") == i("N") + 1
                and i("K") < i("P")
                and abs(i("T") - i("N")) > 1
            ),
        ),
        (
            "heldout-ext-planning-5",
            "ZACQRG",
            lambda i: (
                i("R") == i("A") + 3
                and abs(i("G") - i("Q")) == 1
                and abs(i("C") - i("Q")) == 3
                and i("Z") < i("C")
                and i("R") < i("Q")
            ),
        ),
    ],
)
def test_order_has_exactly_one_solution(fixture, symbols, valid):
    directory = "fixtures_train_v3" if fixture.startswith("train-") else "fixtures_heldout_ext"
    row = json.loads((ROOT / directory / f"{fixture}.json").read_text(encoding="utf-8"))
    separator = "-" if fixture == "train-v3-planning-7" else ""
    solutions = [separator.join(order) for order in permutations(symbols) if valid(order.index)]
    assert solutions == [row["expected"]]
