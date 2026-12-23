"""Private job entry point. Only the parent passes settings over an anonymous pipe."""

import asyncio
import json
import sys
from contextlib import redirect_stdout
from importlib import import_module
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


async def simulations() -> dict:
    """Summarize only scored offline trials. Keep cases and exception details local."""
    from lab_agent.contracts import hex_id

    results = {}
    seed = 313
    for name in ("cognitive", "reasoning", "longitudinal"):
        # The unqualified "reasoning" key is reserved for prohibited private content.
        key = "reasoning_candidate" if name == "reasoning" else name
        try:
            suite = import_module(f"benchmarks.{name}")
            if name == "longitudinal":
                report = await suite.run()
                summary = report["summary"]
                tasks = summary["evaluated"]  # Exclude pending subjective reviews.
                revision = report["version"]
                if revision != "synthetic-v1" or report["execution"] != "completed":
                    raise ValueError("invalid_fixture")
            else:
                report = await suite.run(seed)
                cognitive = name == "cognitive"
                summary = report["arms"]["full" if cognitive else "candidate"]
                tasks = summary["tasks"]
                revision = suite.dataset_digest(seed) if cognitive else report["dataset_digest"]
                if not hex_id(revision, 64):
                    raise ValueError("invalid_digest")
            passed = summary["passed"]
            if (
                type(passed) is not int
                or type(tasks) is not int
                or not (0 <= passed <= tasks and tasks > 0)
            ):
                raise ValueError("invalid_counts")
            results[key] = {"passed": passed, "tasks": tasks, "revision": revision}
        except ImportError:
            results[key] = {"error": "unavailable"}
        except Exception:  # noqa: BLE001 - preserve independent results, including test discovery
            results[key] = {"error": "failed"}
    return results


def main() -> None:
    if sys.platform != "win32":
        raise SystemExit(1)
    sys.path[:0] = [str(HERE), str(ROOT / "src"), str(ROOT)]
    from lab_agent.contracts import Config, Settings, encode, worker_error
    from lab_agent.windows import join_job

    stream = sys.stdout.buffer

    def send(frame: dict) -> None:
        stream.write((encode(frame) + "\n").encode())
        stream.flush()

    def emit(kind: str, data: dict) -> None:
        send({"kind": kind, "data": data})

    reason = "startup"
    try:
        job, approved, options = json.loads(sys.stdin.buffer.readline(4096))
        join_job(job)
        reason = "validation"
        config = Config(**approved)
        settings = Settings.parse(options, config)
        reason = "execution"
        report = dispatch(config, settings, emit)
        reason = "result"
        send({"report": report})
    except Exception as exc:  # noqa: BLE001 - send only fixed public details before exiting.
        emit("error", worker_error(exc, reason))
        raise SystemExit(1) from None


def dispatch(config, settings, emit) -> dict:
    if settings.suite == "compatibility":
        report = compatibility(emit)
        with redirect_stdout(None):  # stdout belongs to the private framed transport.
            report["simulations"] = asyncio.run(simulations())
    else:
        from lab_agent.contracts import ADAPTERS, LANDSCAPE, RESEARCH

        from benchmarks.diagnostics import diagnose
        from benchmarks.lab_trace import capture
        from benchmarks.qualification import qualify
        from violett.prime.ollama import OllamaProvider

        if settings.suite in ADAPTERS:
            from benchmarks.phase_1_adapter.evaluate import benchmark_provider

            provider = benchmark_provider(config.model)
        else:
            provider = OllamaProvider(
                "http://127.0.0.1:11434", config.model, context=settings.context
            )
        with capture(emit):
            if settings.suite == "diagnostic":
                report = asyncio.run(
                    diagnose(provider, config.digest, live=True, tool_diagnostics=True)
                )
            elif settings.suite == "phase_1_adapter_full":
                from lab_agent.phase_1_adapter import run_full

                report = asyncio.run(run_full(provider, config, settings))
            elif settings.suite == "phase_1_adapter":
                from lab_agent.phase_1_adapter import FIXTURE_DIRS, run

                report = asyncio.run(
                    run(
                        provider,
                        config.digest,
                        fixtures_dir=FIXTURE_DIRS[settings.configuration],
                        approved=config,
                        candidate_model=settings.candidate_model,
                        candidate_digest=settings.candidate_digest,
                    )
                )
            elif settings.suite == "phase_f":
                from benchmarks.phase_f.evaluate import evaluate as phase_f

                report = asyncio.run(
                    phase_f(
                        provider,
                        config.digest,
                        commit=config.commit,
                        live=True,
                        configuration=settings.configuration,
                        repeats=settings.repeats,
                    )
                )
            elif settings.suite in RESEARCH:
                from benchmarks.phase_e.evaluate import evaluate as research

                report = asyncio.run(
                    research(
                        provider,
                        config.digest,
                        commit=config.commit,
                        live=True,
                        mode=RESEARCH[settings.suite],
                        repeats=settings.repeats,
                    )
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
    return report


if __name__ == "__main__":
    main()
