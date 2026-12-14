"""Stage and verify Prime conversation changes. Live commands require explicit approval.

Run from the production checkout with its Python. The staging tree contains
reviewed application sources only. The original process environment stays in
memory across the restart. The Windows-user-encrypted baseline remains local.
"""

import argparse
from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
PIN = "18db119f4ae12eae232e13e7a0809b7fc1b7828c688ccb6ac5030bc7edc5dd65"
RUNTIME = ("memory/unified_memory.py", "violett/inference_variants.py",
           "violett/local_s2s_engine.py", "violett_server.py", "violett/conversation_budget.py")
TESTS = ("tests/test_conversation_archive.py", "tests/test_conversation_continuity.py",
         "tests/test_inference_variants.py", "tests/test_conversation_rollout.py",
         "tests/test_conversation_budget.py")
TOOL = "tools/conversation_rollout.py"


@dataclass(frozen=True)
class Release:
    pin: str
    runtime: tuple[str, ...]
    tests: tuple[str, ...]
    edited_tests: tuple[str, ...]
    parent_stage: str | None = None


CONVERSATION = Release(PIN, RUNTIME, TESTS, TESTS)
CAPABILITY_CASES = ("tests/test_capability_grounding.py", "tests/test_capability_rollout.py")
CAPABILITY = Release(
    "b09a5c30d1be9d1564be5e4a939188e78df146663717c1384f663edd35634fb0",
    ("violett/local_s2s_engine.py", "violett/reply_policy.py"),
    TESTS + CAPABILITY_CASES, CAPABILITY_CASES + ("tests/test_conversation_rollout.py",),
    "conversation-20261119-live-v1",
)
HANDOFF = Release(
    "d874c4fdd5f417da725f894322bb66431d80978157ea3f1a3aa2c5fabd10d0fe",
    ("violett/reply_policy.py",),
    CAPABILITY.tests, ("tests/test_capability_grounding.py",),
    "conversation-capability-20261119-v2",
)
RELEASES = {"conversation": CONVERSATION, "capability": CAPABILITY, "handoff": HANDOFF}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def write(path, data):
    require(path.resolve() == path, "Destination is redirected.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        stream.write(data)
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def read(root, name):
    path = root / name
    require(path.is_relative_to(root) and path.resolve() == path and path.is_file(),
            f"Missing or redirected source: {name}")
    return path.read_bytes()


def working_name(root, name):
    alternate = "docs/" + name
    return alternate if name.startswith("violett/") and (root / alternate).is_file() else name


def originals(root):
    directory = root / "state/genesis-overnight/20261119"
    manifest = json.loads(read(directory, "baseline.json"))
    hashes = manifest["source_hashes"]
    require(PIN == manifest["source_sha256"] == sha(encoded(hashes)), "Unknown production baseline.")
    helper = "violett/genesis/baseline.py"
    source = read(root, working_name(root, helper))
    require(sha(source) == hashes[helper], "The baseline recovery helper has changed.")
    namespace = {"__file__": str(root / helper)}
    exec(compile(source, str(root / helper), "exec"), namespace)
    data = namespace["_dpapi"](read(directory, "base.dpapi"), decrypt=True)
    with ZipFile(io.BytesIO(data)) as archive:
        require(len(archive.namelist()) == len(hashes) and set(archive.namelist()) == set(hashes),
                "Baseline archive members changed.")
        files = {name: archive.read(name) for name in hashes}
    require(all(sha(files[n]) == h for n, h in hashes.items()), "Baseline backup cannot be recovered.")
    return files


def stage_path(name):
    require(re.fullmatch(r"conversation-[a-zA-Z0-9_-]{1,65}", name), "Use a conversation-* stage name.")
    area = Path(os.environ["LOCALAPPDATA"]) / "Violett/staging"
    stage = area / name
    require(stage.is_absolute() and stage.resolve() == stage, "Staging path is redirected.")
    return stage


def release_baseline(root, release):
    if release.parent_stage is None:
        return originals(root)
    parent = stage_path(release.parent_stage)
    manifest = json.loads(read(parent, "conversation-manifest.json"))
    require(sha(encoded(manifest)) == release.pin, "The recorded parent source manifest changed.")
    tested = json.loads(read(parent, "conversation-tested.json"))
    active = json.loads(read(parent, "conversation-activation.json"))
    require(tested.get("candidate") == active.get("candidate") == release.pin and
            active.get("state") == "active", "The parent lacks its matching test and activation receipts.")
    files = {name: read(parent, name) for name in manifest}
    require(hashes(files) == manifest, "The parent source backup failed its recovery check.")
    return files


def hashes(files):
    return {name: sha(value) for name, value in files.items()}


def prepare(root, stage, release=CONVERSATION):
    files = release_baseline(root, release)
    for name in (*release.runtime, *release.edited_tests, TOOL):
        files[name] = read(root, working_name(root, name))
    manifest = hashes(files)
    require(not stage.exists(), "Choose a fresh staging directory.")
    stage.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=stage.parent) as temp:
        build = Path(temp) / "source"
        for name, value in files.items():
            write(build / name, value)
        write(build / "conversation-manifest.json", encoded(manifest))
        write(build / ".ready", release.pin.encode())
        build.rename(stage)
    return sha(encoded(manifest))


def checked_stage(stage, base, release=CONVERSATION):
    manifest = json.loads(read(stage, "conversation-manifest.json"))
    changes = {*release.runtime, *release.edited_tests, TOOL}
    require(set(manifest) == set(base) | changes and read(stage, ".ready") == release.pin.encode(),
            "Unexpected staged sources or parent build.")
    for name, checksum in manifest.items():
        require(sha(read(stage, name)) == checksum, f"Staged source changed: {name}")
        if name not in changes:
            require(checksum == sha(base[name]), f"Change outside conversation scope: {name}")
    allowed = set(manifest) | {".ready", "conversation-manifest.json", "conversation-tested.json",
                               "conversation-activation.json"}
    for path in stage.rglob("*"):
        require(path.resolve() == path, "Redirected staging tree entry.")
        if path.is_file():
            require(path.relative_to(stage).as_posix() in allowed, "Unexpected file in staged source.")
    return sha(encoded(manifest))


def verify(stage, base, release=CONVERSATION):
    candidate = checked_stage(stage, base, release)
    receipt = stage / "conversation-tested.json"
    receipt.unlink(missing_ok=True)
    keep = {"SYSTEMROOT", "WINDIR", "LOCALAPPDATA", "USERPROFILE", "APPDATA", "TEMP", "TMP",
            "PATH", "PATHEXT", "COMSPEC", "SYSTEMDRIVE", "PROGRAMFILES", "PROGRAMFILES(X86)",
            "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE"}
    env = {k:v for k,v in os.environ.items() if k.upper() in keep}
    env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PYTHONDONTWRITEBYTECODE="1",
               PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONNOUSERSITE="1")
    result = subprocess.run([sys.executable, "-B", "-m", "tools.genesis_regression", *release.tests],
                            cwd=stage, env=env)
    require(result.returncode == 0 and candidate == checked_stage(stage, base, release),
            "Isolated conversation regression failed or sources changed.")
    write(receipt, encoded({"candidate": candidate, "tests": release.tests, "at": time.time()}))
    return candidate


def current_package(root, base, candidate):
    package = root / "violett"
    require(package.resolve() == package, "The live package path is redirected.")
    names = {n for n in base if n.startswith("violett/")}
    if package.exists():
        require(package.is_dir(), "Invalid live package.")
        actual = {p.relative_to(root).as_posix() for p in package.rglob("*")
                  if p.is_file() and "__pycache__" not in p.parts}
        require(names <= actual <= names | {n for n in candidate if n.startswith("violett/")},
                "The live package contains unreviewed files.")
        for name in actual:
            require(read(root, name) in (base.get(name), candidate.get(name)),
                    f"Live package source drift: {name}")
    return names


def repair_package(root, base, candidate):
    names = current_package(root, base, candidate)
    if (root / "violett").exists():
        return
    with tempfile.TemporaryDirectory(dir=root) as temp:
        target = Path(temp)
        for name in names:
            write(target / name, base[name])
        (target / "violett").rename(root / "violett")
    current_package(root, base, candidate)


def switch(root, base, candidate, target, runtime_names=RUNTIME):
    def current(name):
        path = root / name
        require(path.resolve() == path, "Runtime source is redirected.")
        return read(root,name) if path.exists() else None
    for name in runtime_names:
        require(current(name) in (base.get(name), candidate[name]), f"Concurrent edit: {name}")
    for name in runtime_names:
        before = current(name)
        require(before in (base.get(name), candidate[name]), f"Concurrent edit: {name}")
        if name not in target and before is not None:
            (root / name).unlink()
        elif before != target.get(name):
            write(root / name, target[name])
    require(all(current(n) == target.get(n) for n in runtime_names), "Source switch failed.")


def runtime_tools(stage, root):
    sys.path.insert(0, str(stage))
    try:
        from tools import genesis_rollout as runtime
    finally:
        sys.path.pop(0)
    require(Path(runtime.__file__).resolve() in (stage/"tools/genesis_rollout.py", root/"tools/genesis_rollout.py"),
            "Unexpected operator runtime.")
    runtime.ROOT = root
    runtime.STATE = root / "state/genesis"
    return runtime


def health(runtime, proc):
    runtime.wait_idle(proc, False)
    start = time.perf_counter()
    code, dashboard = runtime.request("/")
    require(code == 200 and b"VIOLETT" in dashboard.upper(), "Prime dashboard failed.")
    idle = runtime.checked_json("/api/genesis/idle")
    require(idle.get("idle") is True and idle.get("active_requests") == idle.get("foreground_sessions") == 0,
            "Prime became busy during its check.")
    return {"pid":proc.pid, "dashboard_ms":round((time.perf_counter()-start)*1000, 1)}


def voice_health(runtime, proc):
    result = health(runtime, proc)
    # The dedicated authenticated socket excludes the fixture from personal memory.
    with tempfile.TemporaryDirectory(prefix="violett-conversation-probe-") as temp:
        child, report = runtime.voice_probe(Path(temp), "voice-check", 1)
        result["voice"] = runtime.probe_result(child, report, 1)
    return result


def stop_owned_child(runtime, child):
    if child is None or child.poll() is not None:
        return
    proc = runtime.hub_process(child.pid)
    if runtime.port_unoccupied():
        runtime.graceful_stop(proc, False, boot=True)
    else:
        require(runtime.owner() == proc, "Another process acquired the hub port.")
        runtime.graceful_stop(proc, False)


def wait_for_port_release(runtime, timeout=40):
    # Windows can retain FIN_WAIT connections briefly after the listener exits.
    deadline = time.monotonic() + timeout
    while not runtime.port_unoccupied():
        require(time.monotonic() < deadline, "The hub port did not clear after shutdown.")
        time.sleep(0.25)


def deploy(root, stage, base, candidate_id, restoring=False, release=CONVERSATION):
    verified = checked_stage(stage, base, release)
    receipt = json.loads(read(stage, "conversation-tested.json"))
    require(receipt.get("candidate") == verified and tuple(receipt.get("tests", ())) == release.tests,
            "This build has no matching isolated regression receipt.")
    require(restoring or verified == candidate_id, "Candidate digest does not match the requested build.")
    candidate = {n: read(stage,n) for n in release.runtime}
    runtime = runtime_tools(stage, root)
    journal = stage / "conversation-activation.json"
    with runtime.rollout_lock():
        current, env = runtime.capture_configuration()
        previous = json.loads(journal.read_bytes()) if journal.exists() else {}
        if restoring:
            require(previous.get("state") == "active" and previous.get("pid") == current.pid and
                    previous.get("created") == current.create_time(), "This build does not own the active hub.")
        else:
            require(previous.get("state") != "active", "This build is already active.")
            if release.parent_stage:
                parent = json.loads(read(stage_path(release.parent_stage), "conversation-activation.json"))
                known = (parent, previous) if previous.get("state") == "restored" else (parent,)
                require(any(s.get("pid") == current.pid and s.get("created") == current.create_time()
                            for s in known), "The listener no longer matches the recorded parent process.")
                require(all(read(root, n) == base[n] for n in release.runtime),
                        "The active runtime no longer matches the parent.")
        runtime.wait_idle(current, False)
        for name in base:
            if name.startswith("violett/") or name.startswith(("docs/","tests/")):
                continue
            if name == TOOL:
                require(read(root, name) == read(stage, name), "The tested rollout tool changed.")
                continue
            require(read(root,name) in (base[name], candidate.get(name, base[name])),
                    f"Live source differs from the verified baseline: {name}")
        repair_package(root, base, candidate)
        # The console helper imports from the canonical working package. This
        # atomic repair also makes the known-good startup recoverable on disk.
        before = voice_health(runtime, current)
        runtime.graceful_stop(current, False)
        child = None
        def record(state, proc, checks):
            status = {"state":state, "candidate":verified, "baseline":release.pin, "pid":proc.pid,
                      "created":proc.create_time(), "before":before, "after":checks, "at":time.time()}
            write(journal, encoded(status))
            return status
        try:
            wait_for_port_release(runtime)
            switch(root, base, candidate, base if restoring else candidate, release.runtime)
            child = runtime.spawn_hub(env)
            proc = runtime.wait_started(child)
            after = voice_health(runtime,proc)
            return record("restored" if restoring else "active", proc, after)
        except BaseException:
            stop_owned_child(runtime, child)
            wait_for_port_release(runtime)
            switch(root, base, candidate, base, release.runtime)
            recovered = runtime.wait_started(runtime.spawn_hub(env))
            record("restored", recovered, voice_health(runtime,recovered))
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare","verify","activate","rollback"))
    parser.add_argument("--stage", required=True)
    parser.add_argument("--release", choices=RELEASES, default="conversation")
    parser.add_argument("--candidate")
    parser.add_argument("--approved", action="store_true")
    args = parser.parse_args()
    stage = stage_path(args.stage)
    release = RELEASES[args.release]
    if args.action == "prepare":
        print(prepare(ROOT, stage, release))
    elif args.action == "verify":
        print(verify(stage, release_baseline(ROOT, release), release))
    else:
        require(args.approved, "Explicit approval is required for a live restart.")
        print(json.dumps(deploy(ROOT, stage, release_baseline(ROOT, release), args.candidate,
                                args.action == "rollback", release)))


if __name__ == "__main__":
    main()
