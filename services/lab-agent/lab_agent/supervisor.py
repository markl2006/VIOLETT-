"""Launch only the reviewed, locally pinned Windows worker with a bounded lifetime."""

import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from .contracts import (
    ADAPTERS,
    EVENT_LIMIT,
    LANDSCAPE,
    REPORT_LIMIT,
    RESEARCH,
    Config,
    Fault,
    Row,
    Settings,
    decode,
    encode,
    require,
    validate_worker_error,
    worker_error,
)
from .windows import Job

ROOT = Path(__file__).resolve().parents[3]
LIMIT_SECONDS = {
    "diagnostic": 900,
    "compatibility": 1800,
    "qualification": 14400,
    "phase_f": 56 * 3600,  # 1600 × 120 s plus preflight, resource checks and analysis
    "phase_1_adapter_full": 20 * 3600,  # 560 × 120 s plus identity and placement checks.
    "phase_1_adapter": 3600,  # One hour for both batches, including device checks.
    **dict.fromkeys(RESEARCH, 48 * 3600),  # 902 × 180 s plus inventory and summary
    **dict.fromkeys(LANDSCAPE, 5400),  # 24 × 180 s maximum plus warmup and resource checks
}


def verify_checkout(config: Config) -> None:
    git = shutil.which("git.exe" if sys.platform == "win32" else "git")
    if not git or not Path(git).is_absolute() or Path(git).resolve().is_relative_to(ROOT):
        raise Fault("git_required")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.pop("VIOLETT_DEBUG_RAW", None)
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")

    def check(*args: str) -> bytes:
        try:
            return subprocess.check_output(
                [
                    git,
                    "--no-optional-locks",
                    "--no-replace-objects",
                    "-c",
                    "core.fsmonitor=false",
                    "-c",
                    "core.hooksPath=/dev/null",
                    *args,
                ],
                cwd=ROOT,
                env=env,
                stdin=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
            ).strip()
        except (OSError, subprocess.SubprocessError):
            raise Fault("checkout_unavailable") from None

    require(
        check("rev-parse", "--verify", "HEAD") == config.commit.encode()
        and not check("status", "--porcelain", "--untracked-files=normal"),
        "checkout_changed",
    )


def worker_environment() -> dict[str, str]:
    # Do not pass credentials, proxy settings, model overrides or Python import paths.
    allowed = {
        "SYSTEMROOT",
        "WINDIR",
        "PROGRAMFILES",
        "PROGRAMW6432",
        "PROGRAMFILES(X86)",
        "LOCALAPPDATA",
        "APPDATA",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "SYSTEMDRIVE",
        "TEMP",
        "TMP",
        "COMSPEC",
        "PATHEXT",
        "PROCESSOR_ARCHITECTURE",
        "NUMBER_OF_PROCESSORS",
    }
    env = {key: val for key, val in os.environ.items() if key.upper() in allowed}
    env["PATH"] = str(Path(os.environ["SYSTEMROOT"]) / "System32")
    return env


def execute(config: Config, settings: Settings, emit: Callable, stop: threading.Event) -> Row:
    require(sys.platform == "win32", "windows_required")
    verify_checkout(config)
    require(not stop.is_set(), "cancelled")
    require(shutil.disk_usage(ROOT).free >= 512 << 20, "storage_limit")
    env = worker_environment()
    debug_raw = settings.suite == "phase_1_adapter" and os.environ.get("VIOLETT_DEBUG_RAW") == "1"
    if debug_raw:
        env["VIOLETT_DEBUG_RAW"] = "1"
    with subprocess.Popen(
        [sys.executable, "-I", "-B", "-u", str(ROOT / "services/lab-agent/worker.py")],
        cwd=ROOT,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        # The worker needs the parent's console for stderr. Stdout stays framed.
        stderr=None if debug_raw else subprocess.DEVNULL,
        creationflags=0 if debug_raw else subprocess.CREATE_NO_WINDOW,
    ) as child:
        try:
            # Worker must join this job before importing or launching a benchmark.
            job = Job()
        except BaseException:
            child.kill()
            raise
        finished = threading.Event()
        expired = threading.Event()

        def watchdog() -> None:
            deadline = time.monotonic() + LIMIT_SECONDS[settings.suite]
            while not finished.wait(0.1):
                if stop.is_set():
                    break
                if time.monotonic() >= deadline:
                    expired.set()
                    break
            job.close()
            if not finished.is_set() and child.poll() is None:
                child.kill()  # also cover a blocked launcher before the job handshake

        guard = threading.Thread(target=watchdog, daemon=True)
        try:
            guard.start()
            assert child.stdin is not None and child.stdout is not None
            child.stdin.write(
                (encode([job.name, config.to_wire(), settings.to_wire()]) + "\n").encode()
            )
            child.stdin.close()
            report = None
            failure = None
            while line := child.stdout.readline(REPORT_LIMIT + 1024):
                require(
                    line.endswith(b"\n") and report is None and failure is None,
                    "invalid_worker_frame",
                )
                frame = decode(line)
                if frame.keys() == {"report"} and type(frame["report"]) is dict:
                    report = frame["report"]
                else:
                    require(
                        frame.keys() == {"kind", "data"}
                        and type(frame["data"]) is dict
                        and len(line) <= EVENT_LIMIT,
                        "invalid_worker_frame",
                    )
                    # A task-level error is recoverable. A worker exception is terminal.
                    if frame["kind"] == "error" and "exception_type" in frame["data"]:
                        validate_worker_error(frame["data"])
                        failure = frame["data"]
                    else:
                        emit(frame["kind"], frame["data"])
            code = child.wait()
            if settings.suite in ADAPTERS and not stop.is_set():
                if expired.is_set():
                    failure = worker_error(Fault("time_limit"), "process")
                elif failure is None and (code != 0 or report is None):
                    failure = worker_error(ChildProcessError(), "process")
                if failure is not None:
                    emit("error", failure)
                    raise Fault(failure["error"])
            require(not expired.is_set(), "time_limit")
            require(code == 0 and report is not None, "worker_failed")
        finally:
            finished.set()
            if guard.ident is not None:
                guard.join()
            else:
                job.close()
                child.kill()
    verify_checkout(config)
    return report
