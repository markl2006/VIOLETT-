"""Build the desktop reader's public task, method and ordered-schedule allowlist.

Run python -m benchmarks.phase_f.catalog after reviewing a new protocol version.
Never serialize private cases, reference operations, observations or answers here.
"""

import json
from hashlib import sha256
from pathlib import Path

from .adapters import INSTRUCTIONS
from .observations import VOCABULARY
from .protocol import ABLATIONS, DEFAULT, PANELS, Profile, manifest, schedule
from .schema import FAMILIES
from .tasks import fingerprint, generate

DESTINATION = Path(__file__).resolve().parents[2] / "apps/lab/src-tauri/src/report/phase_f_v1.json"


def build():
    tasks = generate()
    public = {
        t.id: {
            "family": t.family,
            "variant": t.variant,
            "cluster": t.cluster,
            "difficulty": t.difficulty,
            "parameters": t.parameters,
            "tools": list(t.case.tools),
        }
        for t in tasks
    }
    base = manifest(Profile.parse(DEFAULT), tasks, "0" * 40, INSTRUCTIONS)
    datasets = {}
    orders = {}
    for preset in ("quick", "full", "regression", "capability", "ablation"):
        for family in FAMILIES if preset == "capability" else ("all",):
            for level in range(5):
                key = f"{preset}:{family}:{level}"
                for panel in ABLATIONS if preset == "ablation" else PANELS:
                    profile = Profile.parse(f"{key}:{panel}:practical:standard:trace")
                    subset = profile.select(tasks)
                    if key not in datasets:
                        datasets[key] = fingerprint(subset)
                    for repeats in (1, 2):
                        plan = schedule(profile, subset, repeats)
                        sequence = "".join(f"{n}:{t.id}:{arm}\n" for n, t, arm in plan)
                        orders[f"{key}:{panel}:{repeats}"] = sha256(sequence.encode()).hexdigest()
    return {
        **VOCABULARY,
        "tasks": public,
        "base": base,
        "panels": dict(PANELS),
        "orders": orders,
        "datasets": datasets,
    }


def serialize():
    # One row per task or preset keeps a version diff reviewable.
    catalog = build()
    lines = []
    for key, value in sorted(catalog.items()):
        if key in ("orders", "datasets", "tasks"):
            entries = [
                json.dumps(k) + ": " + json.dumps(v, sort_keys=True)
                for k, v in sorted(value.items())
            ]
            rendered = "{\n    " + ",\n    ".join(entries) + "\n  }"
        else:
            rendered = json.dumps(value, sort_keys=True)
        lines.append(json.dumps(key) + ": " + rendered)
    return "{\n  " + ",\n  ".join(lines) + "\n}\n"


if __name__ == "__main__":
    DESTINATION.write_text(serialize(), encoding="utf-8")
