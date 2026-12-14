"""Source-only tests. All package paths and processes below are fictional."""

from contextlib import nullcontext
import json
from types import SimpleNamespace

import pytest

from tools import conversation_rollout as rollout


def sources():
    original = {n: ("original " + n).encode() for n in rollout.RUNTIME if n != "violett/conversation_budget.py"}
    original["violett/__init__.py"] = b""
    candidate = {n: ("candidate " + n).encode() for n in rollout.RUNTIME}
    return original, candidate


def install_nonpackage(root, original):
    for name, value in original.items():
        if not name.startswith("violett/"):
            rollout.write(root / name, value)


def test_repair_and_recovery_preserve_workspace_and_personal_state(tmp_path):
    original, candidate = sources()
    install_nonpackage(tmp_path, original)
    rollout.write(tmp_path / "state/fictional-user-data", b"retained")
    rollout.repair_package(tmp_path, original, candidate)
    rollout.switch(tmp_path, original, candidate, candidate)
    assert all((tmp_path/n).read_bytes() == b for n,b in candidate.items())
    rollout.repair_package(tmp_path, original, candidate)
    rollout.switch(tmp_path, original, candidate, original)
    assert all((tmp_path/n).read_bytes() == b for n,b in original.items())
    assert not (tmp_path/"violett/conversation_budget.py").exists()
    assert (tmp_path/"state/fictional-user-data").read_bytes() == b"retained"


def test_drift_detected_before_first_write(tmp_path):
    original, candidate = sources()
    install_nonpackage(tmp_path, original)
    rollout.repair_package(tmp_path, original, candidate)
    rollout.write(tmp_path/"violett_server.py", b"concurrent operator edit")
    with pytest.raises(ValueError, match="Concurrent edit"):
        rollout.switch(tmp_path, original, candidate, candidate)
    assert (tmp_path/"memory/unified_memory.py").read_bytes() == original["memory/unified_memory.py"]
    assert (tmp_path/"violett_server.py").read_bytes() == b"concurrent operator edit"


def test_package_repair_preserves_unreviewed_files(tmp_path):
    original, candidate = sources()
    rollout.repair_package(tmp_path, original, candidate)
    rollout.write(tmp_path/"violett/new_work.py", b"another contributor")
    with pytest.raises(ValueError, match="unreviewed"):
        rollout.repair_package(tmp_path, original, candidate)
    assert (tmp_path/"violett/new_work.py").read_bytes() == b"another contributor"


def test_unowned_child_cannot_be_stopped():
    calls = []
    child = SimpleNamespace(pid=3, poll=lambda: None)
    runtime = SimpleNamespace(hub_process=lambda pid: 3, port_unoccupied=lambda: False,
                              owner=lambda: 4, graceful_stop=lambda *args: calls.append(args))
    with pytest.raises(ValueError, match="Another process"):
        rollout.stop_owned_child(runtime, child)
    assert not calls


def test_failed_post_boot_check_restores_originals_and_restarts_old_code(tmp_path, monkeypatch):
    root, stage = tmp_path/"live", tmp_path/"stage"
    original, candidate = sources()
    install_nonpackage(root, original)
    for n, b in candidate.items():
        rollout.write(stage/n, b)
    rollout.write(stage/"conversation-tested.json", rollout.encoded({"candidate":"abc", "tests":rollout.TESTS}))
    def proc(pid):
        return SimpleNamespace(pid=pid, create_time=lambda: pid+10, poll=lambda: None)
    old, new, restored = [proc(i) for i in (1, 2, 3)]
    owners, stopped = [new, restored], []
    env = {"FICTIONAL":"local"}
    def spawn(received):
        assert received is env
        next_proc = owners.pop(0)
        expected = candidate if next_proc is new else original
        assert all((root/n).read_bytes() == b for n,b in expected.items())
        return next_proc
    runtime = SimpleNamespace(rollout_lock=nullcontext, capture_configuration=lambda:(old, env),
                              wait_idle=lambda *args:None, graceful_stop=lambda p,*args:stopped.append(p.pid),
                              port_unoccupied=lambda:True, spawn_hub=spawn, wait_started=lambda p:p)
    def voice_check(unused, p):
        if p is new:
            raise ValueError("synthetic failed health check")
        return {"pid":p.pid}
    monkeypatch.setattr(rollout, "checked_stage", lambda *args:"abc")
    monkeypatch.setattr(rollout, "runtime_tools", lambda *args:runtime)
    monkeypatch.setattr(rollout, "voice_health", voice_check)
    monkeypatch.setattr(rollout, "stop_owned_child", lambda r,c:stopped.append(c.pid))
    with pytest.raises(ValueError, match="synthetic failed"):
        rollout.deploy(root, stage, original, "abc")
    assert stopped == [old.pid, new.pid]
    assert json.loads((stage/"conversation-activation.json").read_bytes())["state"] == "restored"
    assert not (root/"violett/conversation_budget.py").exists()
