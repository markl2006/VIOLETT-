"""Run the nightly sandbox checks and write the vault's morning briefing."""

import asyncio
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from violett.paths import PROJECT_ROOT
from violett.sandbox import CHECKS, execute_run, new_run


def write_morning_briefing(run):
    from memory.unified_memory import VIOLET_DIR

    directory = Path(VIOLET_DIR) / "Sandbox"
    directory.mkdir(parents=True, exist_ok=True)
    started = datetime.fromisoformat(run["started_at"]).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    lines = ["# VIOLETT Nightly Sandbox & Compute Log", "", f"Started {started}", ""]
    for result in run["checks"]:
        status = "Passed" if result["status"] == "passed" else "Needs attention"
        lines.extend([f"## {result['name']}", "", f"**{status}** — {result['summary']}", ""])
        for name, value in result.get("metrics", {}).items():
            lines.append(f"- {name}: {value}")
        lines.append("")
    report = directory / "nightly_log.md"
    report.write_text("\n".join(lines), encoding="utf-8")
    return report


def execute_sandbox():
    load_dotenv(PROJECT_ROOT / ".env")
    run = new_run(CHECKS, source="nightly")
    asyncio.run(execute_run(run))
    report = write_morning_briefing(run)
    print(f"Nightly sandbox finished. Briefing written to {report}")


if __name__ == "__main__":
    execute_sandbox()
