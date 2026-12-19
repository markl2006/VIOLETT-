"""Private job entry point. Only the parent passes settings over an anonymous pipe."""

import asyncio
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def compatibility(emit) -> dict:
    """Run the existing launcher. All test output and paths stay on the workstation."""
    from scripts import windows_tests

    class Progress:
        directory = None
        count = 0

        def write(self, text: str) -> int:
            if self.directory is None and text.startswith("Test output "):
                self.directory = Path(text.removeprefix("Test output ").strip())
            if text.startswith("test_") and " ... " in text:
                self.count += 1
                if self.count == 1 or not self.count % 10:
                    emit("compatibility_progress", {"completed": self.count})
            return len(text)

        def flush(self) -> None:
            pass

    progress = Progress()
    with redirect_stdout(progress):
        code = windows_tests.main()
    folder = progress.directory
    if not folder or folder.resolve().parent != (ROOT / "runtime/windows-tests").resolve():
        raise RuntimeError("missing_summary")
    summary = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    if summary["exit_code"] != code:
        raise RuntimeError("inconsistent_summary")
    emit(
        "compatibility_progress",
        {key: summary[key] for key in ("tests", "outcome", "failures", "errors", "skipped")},
    )
    return {
        field: summary[field]
        for field in (
            "tests",
            "outcome",
            "skipped",
            "errors",
            "failures",
            "expected_failures",
            "unexpected_successes",
            "returncode",
            "exit_code",
            "started_utc",
            "elapsed_seconds",
            "platform",
            "python",
        )
    }


def main() -> None:
    if sys.platform != "win32":
        raise SystemExit(1)
    # If the agent dies or cancels before startup, there is no job to join.
    job, approved, options = json.loads(sys.stdin.buffer.readline(4096))
    sys.path[:0] = [str(HERE), str(ROOT / "src"), str(ROOT)]
    from lab_agent.contracts import LANDSCAPE, Config, Settings, encode
    from lab_agent.windows import join_job

    join_job(job)
    config = Config(**approved)
    settings = Settings.parse(options, config)
    stream = sys.stdout.buffer

    def send(frame: dict) -> None:
        stream.write((encode(frame) + "\n").encode())
        stream.flush()

    def emit(kind: str, data: dict) -> None:
        send({"kind": kind, "data": data})

    if settings.suite == "compatibility":
        report = compatibility(emit)
    else:
        from benchmarks.diagnostics import diagnose
        from benchmarks.lab_trace import capture
        from benchmarks.qualification import qualify
        from violett.prime.ollama import OllamaProvider

        provider = OllamaProvider("http://127.0.0.1:11434", config.model, context=settings.context)
        with capture(emit):
            if settings.suite == "diagnostic":
                report = asyncio.run(
                    diagnose(provider, config.digest, live=True, tool_diagnostics=True)
                )
            elif settings.suite in LANDSCAPE:
                from benchmarks.landscape import evaluate

                report = asyncio.run(
                    evaluate(
                        provider,
                        config.digest,
                        commit=config.commit,
                        suite=settings.suite,
                        repeats=settings.repeats,
                        live=True,
                    )
                )
            else:
                report = asyncio.run(
                    qualify(
                        provider,
                        config.digest,
                        live=True,
                        suite=settings.configuration,
                        seed=settings.seed,
                        repeats=settings.repeats,
                    )
                )
    send({"report": report})


if __name__ == "__main__":
    main()
