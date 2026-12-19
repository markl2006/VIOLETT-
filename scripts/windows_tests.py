"""Run the complete offline unittest suite and save a UTF-8 log and JSON result."""

import argparse
import json
import os
import platform
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from io import TextIOWrapper
from pathlib import Path
from tempfile import mkdtemp
from time import perf_counter
from typing import TextIO

_ROOT = Path(__file__).resolve().parents[1]
_COMMAND = [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"]


@dataclass
class Result:
    tests: int | None = None
    outcome: str = "incomplete"
    skipped: int = 0
    errors: int = 0
    failures: int = 0
    expected_failures: int = 0
    unexpected_successes: int = 0
    returncode: int | None = None

    def parse(self, line: str) -> None:
        if match := re.fullmatch(r"Ran (\d+) tests? in [\d.]+s", line):
            self.tests = int(match[1])
            self.outcome = "incomplete"
        elif (
            self.tests is not None
            and self.outcome == "incomplete"
            and (match := re.fullmatch(r"(OK|FAILED)(?: \((.*)\))?", line))
        ):
            self.outcome = match[1] if self.tests else "empty"
            for label, count in re.findall(r"([a-z ]+)=(\d+)", match[2] or ""):
                key = label.strip().replace(" ", "_")
                if key in {
                    "skipped",
                    "errors",
                    "failures",
                    "expected_failures",
                    "unexpected_successes",
                }:
                    setattr(self, key, int(count))

    def exit_code(self) -> int:
        if self.returncode is None:
            return 2
        if self.returncode < 0:
            return 128 - self.returncode
        if self.returncode:
            # Preserve the original Windows exception code in the report.
            return self.returncode if self.returncode <= 255 else 1
        # Python 3.11 reports success even when discovery found no tests.
        return 0 if self.tests and self.outcome == "OK" else 1


def _run(log: TextIO, result: Result) -> None:
    env = os.environ.copy()
    paths = [str(_ROOT / "src"), str(_ROOT)]
    if previous := env.get("PYTHONPATH"):
        paths.append(previous)
    env.update(
        PYTHONPATH=os.pathsep.join(paths),
        PYTHONIOENCODING="utf-8",
        PYTHONUTF8="1",
        PYTHONUNBUFFERED="1",
        PYTHONDONTWRITEBYTECODE="1",
        PYTHON_COLORS="0",
    )
    with subprocess.Popen(
        _COMMAND,
        cwd=_ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        errors="replace",
    ) as process:
        assert process.stdout is not None
        try:
            for line in process.stdout:
                log.write(line)
                print(line, end="", flush=True)
                result.parse(line.rstrip())
            result.returncode = process.wait()
        except BaseException:
            if process.poll() is None:
                process.kill()
            result.returncode = process.wait()
            raise


def main() -> int:
    argparse.ArgumentParser(description=__doc__).parse_args()
    if isinstance(sys.stdout, TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    started = datetime.now(UTC)
    start = perf_counter()
    runs = _ROOT / "runtime" / "windows-tests"
    runs.mkdir(parents=True, exist_ok=True)
    output = Path(mkdtemp(prefix=f"{started:%Y%m%dT%H%M%SZ}-", dir=runs))
    print(f"Test output {output}", flush=True)
    result = Result()
    with (output / "unittest.log").open("w", encoding="utf-8", buffering=1) as log:
        try:
            _run(log, result)
            code = result.exit_code()
        except KeyboardInterrupt:
            result.outcome, code = "interrupted", 130
        except OSError as error:
            result.outcome, code = "launcher_error", 2
            print(error, file=log)
            print(error)
    summary = {
        **asdict(result),
        "exit_code": code,
        "command": ["python", *_COMMAND[1:]],
        "started_utc": started.isoformat(),
        "elapsed_seconds": round(perf_counter() - start, 3),
        "platform": sys.platform,
        "python": platform.python_version(),
        "log": "unittest.log",
    }
    report = output / "summary.json"
    report.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"Test report {report} (exit {code})")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
