"""Print the reviewable offline Lab catalog. Includes public prompts, never answer labels."""

import json
from dataclasses import asdict, dataclass

from .standardized import load, manifest


@dataclass(frozen=True)
class Plan:
    name: str
    target: str
    scoring: str
    blocker: str

    def __post_init__(self) -> None:
        if not all(isinstance(value, str) and value.strip() for value in asdict(self).values()):
            raise ValueError("Incomplete planning record")


# Data only. There is no executable handler, remote identifier or fallback loader.
PLANNED = (
    Plan("GPQA Diamond", "Diamond science subset", "Exact choice accuracy",
         "Gated access, attribution and evaluation isolation review"),
    Plan("MRCR", "OpenAI December 2025 correction · 2 needles · 32K and 128K targets",
         "Prefix gate and SequenceMatcher ratio",
         "Beyond 8K approval. Synthetic retrieval probes are separate"),
    Plan("LiveCodeBench", "release_v6 · May 2023 – April 2025", "Code generation pass@1",
         "Requires license review and disposable offline OS sandbox"),
    Plan("τ²-bench", "English retail · text-v1", "Final state and interaction checks",
         "Requires isolated tools, reset and approved user simulator"),
    Plan("SWE-bench Verified", "Verified issues", "Resolved test fraction",
         "Isolated repository and dependency images required"),
    Plan("OSWorld", "Pinned desktop tasks", "Environment state checks",
         "Disposable VM and isolated accounts required"),
    Plan("AIME", "2025 I and II separately", "Exact integer",
         "Question redistribution and contamination checks"),
    Plan("Humanity’s Last Exam", "Public text partition", "Versioned answer grading",
         "Dataset review and authorized grader required"),
    Plan("FrontierMath", "Authorized partition only", "Owner evaluation",
         "Restricted access and external scoring review"),
)


def catalog() -> dict:
    return {
        "planned": [asdict(p) for p in PLANNED],
        "suites": {
            name: {
                "adapter": manifest(name),
                "tasks": [
                    {"task": c.task, "category": c.category, "prompt": c.prompt}
                    for c in load(name)
                ],
            }
            for name in ("ifeval", "mmlu_pro")
        },
    }


if __name__ == "__main__":
    print(json.dumps(catalog(), ensure_ascii=False, indent=2))
