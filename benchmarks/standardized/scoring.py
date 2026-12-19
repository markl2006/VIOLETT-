"""Pure, bounded smoke adapters. No remote imports, provider or dataset access.

Adapted for selected checks only from Google IFEval (Copyright 2026 The Google
Research Authors) and TIGER-AI-Lab MMLU-Pro. See README.md and Apache-2.0.txt.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

Score = dict[str, bool | None]
Check = Callable[[str], bool]


@dataclass(frozen=True, slots=True)
class Case:
    task: str
    category: str
    prompt: str
    _grade: Callable[[str], Score] = field(repr=False, compare=False)

    def score(self, response: str) -> Score:
        if type(response) is not str or len(response) > 65536:
            raise ValueError("Invalid smoke response")
        return self._grade(response)


def _title(text: str) -> bool:
    # TitleChecker greedily matches from the first << to the final >> on each
    # line. Avoid repeated regex scans on long runs of unmatched opening brackets.
    for line in text.split("\n"):
        start, end = line.find("<<"), line.rfind(">>")
        if start >= 0 and end > start + 2:
            if line[start : end + 2].lstrip("<").rstrip(">").strip():
                return True
    return False


def _json(text: str) -> bool:
    text = text.strip()
    for prefix in ("```json", "```Json", "```JSON", "```"):
        text = text.removeprefix(prefix)
    try:
        json.loads(text.removesuffix("```").strip())
    except (ValueError, RecursionError):
        return False
    return True


def _placeholders(text: str) -> int:
    # Same non-overlapping, single-line matches as IFEval's \[.*?\].
    return sum("[" in part for line in text.split("\n") for part in line.split("]")[:-1])


def _constraint(name: str, args: dict[str, Any]) -> Check:
    if name == "punctuation:no_comma" and args == {}:
        return lambda text: "," not in text
    if name == "detectable_format:json_format" and args == {}:
        return _json
    if name == "detectable_format:title" and args == {}:
        return _title
    if name == "detectable_content:number_placeholders" and args.keys() == {"num_placeholders"}:
        count = args["num_placeholders"]
        if type(count) is int and count > 0:
            return lambda text: _placeholders(text) >= count
    if name == "combination:repeat_prompt" and args.keys() == {"prompt_to_repeat"}:
        prefix = args["prompt_to_repeat"]
        if isinstance(prefix, str) and prefix.strip():
            return lambda text: text.strip().lower().startswith(prefix.strip().lower())
    raise ValueError("Unsupported IFEval instruction")


def ifeval(row: dict[str, Any]) -> Case:
    key, prompt = row["key"], row["prompt"]
    names, args = row["instruction_id_list"], row["kwargs"]
    if (
        type(key) is not int
        or key < 0
        or not isinstance(prompt, str)
        or not prompt.strip()
        or not isinstance(names, list)
        or not names
        or not isinstance(args, list)
        or not all(isinstance(arg, dict) for arg in args)
    ):
        raise ValueError("Invalid IFEval row")
    checks = [_constraint(name, arg) for name, arg in zip(names, args, strict=True)]

    def grade(response: str) -> Score:
        lines = response.split("\n")
        variants = [response]
        for part in (lines[1:], lines[:-1], lines[1:-1]):
            variants.append("\n".join(part).strip())
        variants += [variant.replace("*", "") for variant in variants]
        # The official loose rule takes the best variant independently per instruction.
        strict = bool(response.strip()) and all(check(response) for check in checks)
        loose = all(any(text.strip() and check(text) for text in variants) for check in checks)
        return {"strict": strict, "loose": loose, "correct": None}

    return Case(f"ifeval_{key}", names[0].split(":")[0], prompt, grade)


def extract_answer(text: str) -> str | None:
    """TIGER's three ordered local extraction passes, with bounded scans."""
    explicit = re.search(r"answer is \(?([A-J])\)?", text)
    if explicit:
        return explicit[1]
    labeled = re.search(r"^.*[aA]nswer:\s*([A-J])", text, re.MULTILINE)
    if labeled:
        return labeled[1]
    letters = re.findall(r"\b[A-J]\b", text)
    return letters[-1] if letters else None


def mmlu_pro(row: dict[str, Any]) -> Case:
    key, category, question = row["question_id"], row["category"], row["question"]
    options, index, label = row["options"], row["answer_index"], row["answer"]
    if (
        type(key) is not int
        or key < 0
        or category not in ("math", "physics")
        or not isinstance(question, str)
        or not question.strip()
        or not isinstance(options, list)
        or len(options) != 10
        or not all(isinstance(opt, str) and opt.strip() for opt in options)
    ):
        raise ValueError("Invalid MMLU-Pro row")
    choices = [opt for opt in options if opt != "N/A"]
    if (
        len(choices) < 2
        or len(choices) != len(set(choices))
        or choices != options[: len(choices)]
        or type(index) is not int
        or not 0 <= index < len(choices)
        or label != "ABCDEFGHIJ"[index]
    ):
        raise ValueError("Invalid MMLU-Pro choices or label")
    listing = "\n".join(f"{letter}. {opt}" for letter, opt in zip("ABCDEFGHIJ", choices))
    prompt = (
        'Choose the correct option. End with "The answer is (X)" using the correct letter.\n'
        f"Question:\n{question}\nOptions:\n{listing}\nAnswer:"
    )

    def grade(response: str) -> Score:
        # No synthetic random hits when extraction returns None.
        return {"strict": None, "loose": None, "correct": extract_answer(response) == label}

    return Case(f"mmlu_pro_{key}", category, prompt, grade)
