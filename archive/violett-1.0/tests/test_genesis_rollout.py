"""The external watchdog's tests use synthetic files, process handles and HTTP replies."""

import base64
import io
import json
from types import SimpleNamespace
from unittest.mock import MagicMock
from zipfile import ZipFile

import pytest

from tools import genesis_rollout as r


def put(root, name, value):
    path = root / name
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(value)


def backed_up(tmp_path):
    root, archive = tmp_path / "app", tmp_path / "backup"
    names = (*r.RESTORE_FILES, "other.py")
    originals = {n: ("old " + n).encode() for n in names}
    for name, body in originals.items():
        put(root, name, body)
    hashes = {n: r.digest(body) for n, body in originals.items()}
    pin = r.digest(r.encoded(hashes))
    put(archive, "manifest.json", r.encoded({"sources": hashes, "format": 1, "source_sha256": pin}))
    data = io.BytesIO()
    with ZipFile(data, "w") as z:
        for name, body in originals.items():
            z.writestr(name, body)
    put(archive, "source.zip.dpapi", data.getvalue())
    return root, archive, pin, names, originals


def plain(data, *, decrypt):
    assert decrypt is True
    return data


def test_restore_preflights_whole_backup_and_preserves_other_files(tmp_path):
    root, archive, pin, names, originals = backed_up(tmp_path)
    for n in r.RESTORE_FILES:
        put(root, n, b"candidate")
    put(root, "memory.db", b"untouched")
    scope = r.baseline_sources(root, archive, pin, plain, names)
    current = r.candidate_files(root)
    put(root, r.RESTORE_FILES[-1], b"operator change")
    with pytest.raises(r.Refused, match="operator changed"):
        r.restore_sources(root, scope, current)
    assert (root / r.RESTORE_FILES[0]).read_bytes() == b"candidate"
    put(root, r.RESTORE_FILES[-1], b"candidate")
    r.restore_sources(root, scope, current)
    r.restore_sources(root, scope, current)  # Retrying after completion is harmless.
    assert all((root / n).read_bytes() == body for n, body in originals.items())
    assert (root / "memory.db").read_bytes() == b"untouched"


def test_bad_pin_and_out_of_scope_change_block_before_restore(tmp_path):
    root, archive, pin, names, _ = backed_up(tmp_path)
    with pytest.raises(r.Refused, match="pinned"):
        r.baseline_sources(root, archive, "0"*64, plain, names)
    put(root, "other.py", b"new unrelated work")
    with pytest.raises(r.Refused, match="outside"):
        r.baseline_sources(root, archive, pin, plain, names)


def test_sealed_candidate_can_be_recovered_without_runtime_data(tmp_path):
    root, _, _, _, _ = backed_up(tmp_path)
    put(root, "personal.db", b"private")
    def codec(data, decrypt=False):
        return bytes(b ^ 37 for b in data)
    files = r.candidate_files(root)
    checksum = r.seal_reviewed_changes(root, tmp_path, files, codec)
    sealed = (tmp_path / "reviewed-source.zip.dpapi").read_bytes()
    assert not sealed.startswith(b"PK") and r.digest(sealed) == checksum
    with ZipFile(io.BytesIO(codec(sealed, decrypt=True))) as z:
        assert z.namelist() == list(r.RESTORE_FILES)
        assert all(r.digest(z.read(n)) == files[n] for n in z.namelist())


def test_restore_write_failure_reinstates_previous_bytes(tmp_path):
    root, archive, pin, names, _ = backed_up(tmp_path)
    desired = r.baseline_sources(root, archive, pin, plain, names)
    for n in r.RESTORE_FILES:
        put(root, n, b"next")
    def write(path, body):
        if path == root / r.RESTORE_FILES[2]:
            raise OSError("simulated locked file")
        path.write_bytes(body)
    with pytest.raises(OSError):
        r.restore_sources(root, desired, r.candidate_files(root), write)
    assert all((root / n).read_bytes() == b"next" for n in r.RESTORE_FILES)


def test_closed_app_gate_and_accepted_websocket(tmp_path, monkeypatch):
    body = {"idle": True, "foreground_sessions": 1, "active_requests": 0}
    monkeypatch.setattr(r, "request", lambda *_a, **_k: (200, r.encoded(body)))
    assert not r.application_idle(False)
    monkeypatch.setattr(r, "request", lambda *_a, **_k: (404, b""))
    assert not r.application_idle(False)
    assert r.application_idle(True)
    log = tmp_path / "test.log"
    log.write_text("INFO: Started server process [1234]\nINFO: 127.0.0.1:5566 - \"WebSocket /ws/audio\" [accepted]\nINFO: connection open")
    assert not r.websocket_log_quiet(log, 1234, {5566})
    assert not r.websocket_log_quiet(log, 1235, {7755})
    assert r.websocket_log_quiet(log, 1234, {7755})


def test_browser_preconnections_require_multiple_fresh_foreground_admissions(monkeypatch):
    proc = SimpleNamespace(pid=42)
    monkeypatch.setattr(r, "socket_peers", lambda p: ((1234,4500,1.0),))
    monkeypatch.setattr(r, "application_idle", lambda legacy: True)
    monkeypatch.setattr(r, "single_legacy_worker", lambda pid: True)
    monkeypatch.setattr(r, "websocket_log_quiet", lambda *args: True)
    calls = iter((10, 10, 11, 12))
    monkeypatch.setattr(r, "checked_json", lambda path: {"calls": next(calls), "enabled": True})
    monkeypatch.setattr(r.time, "sleep", lambda _: None)
    r.wait_idle(proc, True)
    assert list(calls) == []


def test_voice_threshold_requires_relative_and_absolute_regression():
    def result(p50, p95):
        return {"first_browser_output_ms_p50": p50, "first_browser_output_ms_p95": p95}
    assert r.voice_regression(result(500,800), result(650,1050))
    assert not r.voice_regression(result(500,800), result(650,980))
    assert not r.voice_regression(result(900,1200), result(1090,1400))


@pytest.mark.parametrize("pcm,ok", [
    (b"\x00\x20\x00\xe0" * 2400, True), (b"\0" * 9600, False),
    (b"\xff\x7f" * 4800, False), (b"OggS" + b"\x00\x20\x00\xe0" * 2400, False),
    (b"\x00\x20\x00\xe0" * 2400 + b"\xff", False),
])
def test_health_checks_verify_ephemeral_local_audio_without_saving_it(monkeypatch, pcm, ok):
    payloads = []
    monkeypatch.setattr(r, "request", lambda path: (200,b"<h1>Violett</h1>") if path == "/" else pytest.fail())
    def checked(path, body, *, timeout):
        assert path == "/api/prompt" and timeout == 60
        payloads.append((body["prompt"],body["mute_speech"]))
        return {"status":"ok","reply":"" if body["prompt"]=="Stop speaking" else "Hi, Mark.",
                "mute_speech":body["mute_speech"],"audio_b64":None if body["mute_speech"] else base64.b64encode(pcm).decode()}
    monkeypatch.setattr(r, "checked_json", checked)
    if ok:
        result = r.health()
        assert result["local_audio"] and result["local_audio_bytes"] == len(pcm) and result["local_audio_duration_ms"] == 200
        assert result["local_audio_response_ms"] >= 0
        assert all(type(v) in {bool,int,float} for v in result.values())
    else:
        with pytest.raises(r.Refused):
            r.health()
    assert payloads == [("Stop speaking", True), ("Hello", True), ("Hello", False)]


def test_rollback_stops_owned_preview_before_replacing_sources(tmp_path, monkeypatch):
    # No actual configuration, supervisor, files or listener is touched.
    calls = []
    candidate = {n:r.digest(b"new") for n in r.RESTORE_FILES}
    originals = {n:b"old" for n in r.RESTORE_FILES}
    old = SimpleNamespace(pid=7)
    preview = SimpleNamespace(pid=10, poll=lambda: None)
    restored = SimpleNamespace(pid=12, poll=lambda: None)
    children = iter([preview, restored])
    monkeypatch.setattr(r,"STATE",tmp_path)
    monkeypatch.setattr(r,"fetch_verified_tests",lambda *args: None)
    monkeypatch.setattr(r,"baseline_sources",lambda *args: originals)
    monkeypatch.setattr(r,"candidate_files",lambda root: candidate)
    monkeypatch.setattr(r,"seal_reviewed_changes",lambda *_: "sealed")
    monkeypatch.setattr(r,"capture_configuration",lambda: (old,{"VIOLETT_NATIVE_PORT":"8081"}))
    monkeypatch.setattr(r,"request",lambda *args: (404,b""))
    monkeypatch.setattr(r,"wait_idle",lambda *args: None)
    monkeypatch.setattr(r,"health",lambda: {"health":True})
    monkeypatch.setattr(r,"graceful_stop",lambda proc, *_args, **kwargs: calls.append(("stop",proc.pid)))
    def spawn(env):
        child = next(children)
        calls.append(("start",child.pid))
        assert env == {"VIOLETT_NATIVE_PORT":"8081"}
        return child
    monkeypatch.setattr(r,"spawn_hub",spawn)
    monkeypatch.setattr(r,"wait_started",lambda child: child)
    monkeypatch.setattr(r,"checked_json",lambda *args: {"control":{"mode":"ready"}})
    monkeypatch.setattr(r,"voice_probe",lambda *args: (_ for _ in ()).throw(r.Refused("probe failed")))
    monkeypatch.setattr(r,"emergency",lambda *_: calls.append(("emergency",0)))
    occupancy = iter([False, True])
    monkeypatch.setattr(r,"port_unoccupied",lambda: next(occupancy))
    monkeypatch.setattr(r,"owner",lambda: preview)
    monkeypatch.setattr(r,"restore_sources",lambda *_: calls.append(("restore",0)))
    with pytest.raises(r.Refused, match="verified previous"):
        r.rollout(tmp_path, "test")
    assert calls == [("stop",7),("start",10),("emergency",0),("stop",10),("restore",0),("start",12)]
    result = json.loads(next(tmp_path.glob("*/status.json")).read_bytes())
    assert result["stage"] == "rolled back" and result["restored_pid"] == 12


def test_refuse_live_run_without_authorization(monkeypatch):
    monkeypatch.setattr(r,"rollout_lock",lambda: pytest.fail("Touched operational state"))
    if r.os.name == "nt":
        with pytest.raises(r.Refused,match="approval"):
            r.main(["run","--candidate","fake"])


@pytest.mark.parametrize("terminal,active", [("completed", True), ("failed", False)])
def test_one_campaign_runs_to_terminal_state_and_retains_inconclusive_evidence(tmp_path, monkeypatch, terminal, active):
    before = {"trials":3, "successful":3, "first_browser_output_ms_p50":400, "first_browser_output_ms_p95":420}
    calls = []
    ledger = MagicMock()
    result_path = tmp_path/"campaign-on.json"
    class Child:
        def poll(self):
            return 0 if (not active or (tmp_path/"campaign-on.start").exists()) else None
        def wait(self, timeout):
            return self.poll()
    def launch(folder, name, repeats, gated):
        assert gated and not calls
        (folder/"campaign-on.ready").touch()
        result_path.write_bytes(r.encoded({"summary":before, "trials":[{"started_unix":0,"finished_unix":10}]*3}))
        return Child(), result_path
    monkeypatch.setattr(r, "voice_probe", launch)
    monkeypatch.setattr(r, "control", lambda action, **fields: calls.append(action) or {"id":6})
    monkeypatch.setattr(r, "check_compute", lambda _: None)
    monkeypatch.setattr(r.time, "sleep", lambda _: None)
    states = iter(("idle", "running", terminal) if active else ("idle", terminal))
    def snapshot(path):
        state = next(states)
        return {"baseline":{"prime_source_sha256":r.PIN}, "control":{"mode":"ready"},
                "workers":[], "inference":{"model_available":True, "queue":{"active":"genesis" if state=="running" else None},
                "genesis":{"calls":6, "preemptions":0}},
                "campaigns":[{"id":6,"mode":"qwen","status":state,"started":0,"finished":None,"usage":{},
                              "baseline":{"prime_source_sha256":r.PIN}}]}
    monkeypatch.setattr(r, "checked_json", snapshot)
    assert r.run_campaign(ledger,tmp_path,before,lambda _:None) == (6,terminal)
    assert calls == ["start"]
    assert (tmp_path/"campaign-on.start").exists() is active
    ledger.export_report.assert_called_once_with(6)
    titles = [call.args[1] for call in ledger.record_verification.call_args_list]
    assert ("Foreground measurement overlap" if active else "Foreground comparison inconclusive") in titles
def test_closed_socket_is_quiet_on_installed_psutil(monkeypatch):
    from types import SimpleNamespace
    from tools import genesis_rollout as watchdog
    process = object()
    closed = SimpleNamespace(laddr=SimpleNamespace(port=watchdog.PORT), status=watchdog.psutil.CONN_CLOSE)
    monkeypatch.setattr(watchdog.psutil, "net_connections", lambda **kw: [closed])
    monkeypatch.setattr(watchdog, "owner", lambda: process)
    assert watchdog.socket_peers(process) == ()
    assert watchdog.port_unoccupied()

