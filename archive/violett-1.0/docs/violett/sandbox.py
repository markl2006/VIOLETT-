"""Fixed diagnostics shared by the sandbox dashboard and nightly runner."""

import asyncio
import json
import logging
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from violett.hardware import get_gpu_telemetry
from violett.paths import STATE_DIR

RUNS_DIR = STATE_DIR / "sandbox"
logger = logging.getLogger(__name__)


class CheckIssue(Exception):
    """Diagnostic condition that can be shown directly in the sandbox."""


def check_gpu():
    gpu = get_gpu_telemetry()
    if "error" in gpu:
        raise CheckIssue("NVIDIA telemetry is unavailable. Check that nvidia-smi can read the GPU.")
    return gpu["name"], {
        "VRAM in use": f"{gpu['used_vram_mb']:,} / {gpu['total_vram_mb']:,} MB",
        "Temperature": f"{gpu['temp_c']} °C",
        "GPU load": f"{gpu['gpu_util_pct']}%",
    }


def check_router():
    from violett.model_router import ModelDecision, classify_complexity

    cases = (
        ("What is thermal expansion?", ModelDecision.LOCAL_5080, "Local"),
        ("Compare the tradeoffs of two layouts", ModelDecision.CLAUDE_HAIKU, "Haiku"),
        ("Implement a report generator", ModelDecision.CLAUDE_SONNET, "Sonnet"),
    )
    for prompt, expected, label in cases:
        if classify_complexity(prompt)[0] != expected:
            raise CheckIssue(f"The {label} example went to a different tier than expected.")
    return "All three sample prompts went to their expected tiers.", {
        "Basic knowledge": "Local",
        "Comparison": "Haiku",
        "Implementation": "Sonnet",
    }


def check_memory():
    from memory.unified_memory import DB_FILE

    database = Path(DB_FILE)
    if not database.is_file():
        raise CheckIssue("The memory database has not been created yet.")
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)) as conn:
        sessions = conn.execute("SELECT COUNT(*) FROM archived_sessions").fetchone()[0]
        facts = conn.execute("SELECT COUNT(*) FROM semantic_facts").fetchone()[0]
    return "The memory database is readable.", {
        "Archived sessions": f"{sessions:,}",
        "Saved facts": f"{facts:,}",
    }


async def check_web():
    from tools.web_search import search_web, web_enabled

    if not web_enabled():
        raise CheckIssue("Web search is disabled in Violett’s configuration.")
    results = await asyncio.wait_for(search_web("Even Realities G2 smart glasses features", max_results=2), 25)
    if not results:
        raise CheckIssue("The public search providers returned no results for the test query.")
    count = len(results)
    return f"Found {count} public {'source' if count == 1 else 'sources'} for the G2 test query.", {}


CHECKS = {
    "gpu": {
        "name": "GPU telemetry",
        "description": "Read VRAM, temperature, and load from the RTX 5080.",
        "network": False,
        "run": check_gpu,
    },
    "router": {
        "name": "Model routing",
        "description": "Test how basic, comparison, and implementation prompts are routed.",
        "network": False,
        "run": check_router,
    },
    "memory": {
        "name": "Memory database",
        "description": "Check database access and count saved facts and sessions.",
        "network": False,
        "run": check_memory,
    },
    "web": {
        "name": "Web search",
        "description": "Send a fixed G2 query to Violett’s public search providers.",
        "network": True,
        "run": check_web,
    },
}


def check_catalog():
    return [
        {"id": key, "name": check["name"], "description": check["description"], "network": check["network"]}
        for key, check in CHECKS.items()
    ]


def new_run(check_ids, source):
    return {
        "id": uuid4().hex,
        "source": source,
        "started_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "status": "running",
        "checks": [
            {"id": key, "name": CHECKS[key]["name"], "status": "queued"}
            for key in check_ids
        ],
    }


async def execute_run(run):
    start = perf_counter()
    for result in run["checks"]:
        result["status"] = "running"
        check_start = perf_counter()
        try:
            check = CHECKS[result["id"]]
            if check["network"]:
                summary, metrics = await check["run"]()
            else:
                summary, metrics = await asyncio.to_thread(check["run"])
            result.update(status="passed", summary=summary, metrics=metrics)
        except CheckIssue as exc:
            result.update(status="failed", summary=str(exc))
        except TimeoutError:
            result.update(status="failed", summary="The check timed out.")
        except Exception:
            logger.exception("Sandbox check failed: %s", result["id"])
            result.update(status="failed", summary="The check could not finish. See the hub log for details.")
        result["duration_ms"] = round((perf_counter() - check_start) * 1000, 2)

    run["status"] = "passed" if all(result["status"] == "passed" for result in run["checks"]) else "failed"
    run["duration_ms"] = round((perf_counter() - start) * 1000, 2)
    await asyncio.to_thread(save_run, run)


def save_run(run):
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    name = run["started_at"].replace(":", "").replace("+", "_") + "_" + run["id"]
    pending = RUNS_DIR / (name + ".tmp")
    try:
        pending.write_text(json.dumps(run, ensure_ascii=False), encoding="utf-8")
        os.replace(pending, pending.with_suffix(".json"))
    finally:
        pending.unlink(missing_ok=True)


def recent_runs(limit=12):
    runs = []
    for path in sorted(RUNS_DIR.glob("*.json"), reverse=True):
        try:
            run = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            logger.warning("Could not read sandbox report %s", path.name)
            continue
        if isinstance(run, dict) and "id" in run and isinstance(run.get("checks"), list):
            runs.append(run)
        if len(runs) == limit:
            break
    return runs
