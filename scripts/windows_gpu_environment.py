"""Identify an inclusion-minimal working NVIDIA-SMI environment on this Windows host.

Queries telemetry only. No inference, downloads, GPU changes or service changes.
Run from the checkout with PYTHONPATH=src. JSON contains variable names and
validated telemetry, never environment values or raw errors.
"""

import json
import subprocess
import sys
from collections.abc import Callable

from benchmarks.diagnostics import _gpu, _gpu_command
from violett.prime.routing import ModelError


def investigate(env: dict[str, str], query: Callable[[dict[str, str]], bool]) -> dict[str, object]:
    """Deletion trials establish sufficiency on this host, not a universal driver ABI."""
    trials = []

    def test(label: str, candidate: dict[str, str]) -> bool:
        ok = query(candidate)
        trials.append({"case": label, "variables": sorted(candidate), "ok": ok})
        return ok

    minimal = {"SystemRoot": env["SystemRoot"]}
    test("original_systemroot_only", minimal)
    # Isolate single additions before testing the compatibility environment.
    for key in sorted(env.keys() - minimal.keys()):
        test("add_" + key, {**minimal, key: env[key]})
    working = dict(env)
    if not test("controlled", working):
        return {"ok": False, "trials": trials, "error": "controlled_environment_failed"}
    # Removing entries sequentially catches dependencies between variables.
    # Keep SystemRoot and the controlled PATH as the supported process policy.
    for key in sorted(working.keys() - {"SystemRoot", "PATH"}):
        reduced = {name: value for name, value in working.items() if name != key}
        if test("remove_" + key, reduced):
            working = reduced
    confirmed = test("confirm_reduced", working) and test("confirm_controlled", env)
    return {
        "ok": confirmed,
        "trials": trials,
        "working_variables": sorted(working),
        "scope": "this_host_this_driver_this_order",
    }


def main() -> int:
    if sys.platform != "win32":
        print(json.dumps({"ok": False, "error": "windows_required"}))
        return 1
    try:
        executable, env = _gpu_command()

        def query(candidate: dict[str, str]) -> bool:
            try:
                result = subprocess.run(
                    [
                        str(executable),
                        "--query-gpu=name,driver_version,memory.total,memory.free,utilization.gpu",
                        "--format=csv,noheader,nounits",
                    ],
                    env=candidate,
                    cwd=executable.parent,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=True,
                    text=True,
                )
                _gpu(result.stdout)
                return True
            except (OSError, subprocess.SubprocessError, UnicodeError, ModelError):
                return False

        report = investigate(env, query)
    except (OSError, ModelError):
        report = {"ok": False, "error": "gpu_unavailable"}
    print(json.dumps(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
