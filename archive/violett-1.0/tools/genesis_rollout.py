"""External, local operator watchdog for a single Genesis preview on Windows.

Run via the preview hub's Python, from the VIOLETT root. It never restores a
database, a model, an environment file or any source outside RESTORE_FILES.
"""

import argparse
import base64
import binascii
from contextlib import contextmanager
import ctypes
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from zipfile import ZIP_DEFLATED, ZipFile

import psutil

from violett.genesis.baseline import (
    PRIME_FILES, ROOT, _dpapi, atomic_file, digest, encoded, source_file,
)


PIN = "4ac5bef4ac2aeb93c0399eaad01b2f2e5a4745f1fc0378ba635f9581e5d89e3b"
RESTORE_FILES = (
    "violett_server.py", "violett/local_s2s_engine.py", "assets/sandbox/index.html",
    "assets/sandbox/sandbox.js", "memory/unified_memory.py", "violett/memory_engine.py",
)
PORT = 8766
BASE = f"http://127.0.0.1:{PORT}"
ARGS = ["-m", "uvicorn", "violett_server:app", "--host", "127.0.0.1", "--port", str(PORT)]
ARCHIVE = ROOT / "state/genesis/prime-baselines" / PIN
STATE = ROOT / "state/genesis"
LOGS = Path(tempfile.gettempdir())


class Refused(Exception):
    """A static, public-safe operator message."""


def require(value, message):
    if not value:
        raise Refused(message)


def baseline_sources(root, archive, expected_pin=PIN, decrypt=_dpapi, prime_files=PRIME_FILES):
    """Verify the entire encrypted backup before using only the approved members."""
    receipt = json.loads((archive / "manifest.json").read_bytes())
    hashes = receipt["sources"]
    require(receipt.get("format") == 1 and set(hashes) == set(prime_files) and
            digest(encoded(hashes)) == receipt.get("source_sha256") == expected_pin,
            "Prime source manifest does not match the pinned digest.")
    with ZipFile(io.BytesIO(decrypt((archive / "source.zip.dpapi").read_bytes(), decrypt=True))) as z:
        require(len(z.namelist()) == len(hashes) and set(z.namelist()) == set(hashes),
                "The encrypted backup has unexpected members.")
        result = {}
        for name, checksum in hashes.items():
            original = z.read(name)
            require(digest(original) == checksum, "An encrypted source failed its hash check.")
            if name in RESTORE_FILES:
                result[name] = original
            else:
                require(digest(source_file(root, name)) == checksum,
                        "A Prime file outside the rollback scope has changed.")
    require(set(result) == set(RESTORE_FILES), "The backup omits a required source.")
    return result


def candidate_files(root):
    names = list(RESTORE_FILES)
    names.extend(p.relative_to(root).as_posix() for p in (root / "violett/genesis").glob("*.py"))
    names.extend(p.relative_to(root).as_posix() for p in (root / "assets/genesis").glob("*") if p.is_file())
    names.extend(p.relative_to(root).as_posix() for p in (root / "tools").glob("genesis_*.py"))
    return {name: digest(source_file(root, name)) for name in sorted(names)}


def restore_sources(root, originals, expected, write=atomic_file):
    require(set(originals) == set(RESTORE_FILES), "Unexpected rollback scope.")
    to_write = {}
    for name in RESTORE_FILES:
        before = source_file(root, name)
        require(digest(before) in (expected.get(name), digest(originals[name])),
                "An operator changed a Prime source. Rollback requires review.")
        if before != originals[name]:
            to_write[name] = before
    replaced = []
    try:
        for name, before in to_write.items():
            require(source_file(root, name) == before, "A Prime source changed during rollback.")
            write(root / name, originals[name])
            replaced.append(name)
    except BaseException:
        for name in reversed(replaced):
            require(source_file(root, name) == originals[name], "Another writer interrupted recovery.")
            write(root / name, to_write[name])
        raise
    require(all(source_file(root, n) == data for n, data in originals.items()),
            "Rollback source verification failed.")


def seal_reviewed_changes(root, folder, files, crypt=_dpapi):
    content = io.BytesIO()
    with ZipFile(content, "w", ZIP_DEFLATED) as archive:
        for name in RESTORE_FILES:
            source = source_file(root, name)
            require(digest(source) == files[name], "The reviewed source changed before candidate backup.")
            archive.writestr(name, source)
    path = folder / "reviewed-source.zip.dpapi"
    atomic_file(path, crypt(content.getvalue()))
    with ZipFile(io.BytesIO(crypt(path.read_bytes(), decrypt=True))) as check:
        require(check.namelist() == list(RESTORE_FILES) and all(digest(check.read(n)) == files[n] for n in RESTORE_FILES),
                "The encrypted candidate archive failed its recovery check.")
    return digest(path.read_bytes())


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(path, payload=None, timeout=8, headers=None):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    req = urllib.request.Request(BASE + path, data=encoded(payload) if payload is not None else None,
                                 headers={"Content-Type": "application/json", "Connection": "close", **(headers or {})})
    try:
        with opener.open(req, timeout=timeout) as res:
            return res.status, res.read(4 * 1024 * 1024)
    except urllib.error.HTTPError as exc:
        return exc.code, b""


def checked_json(path, payload=None, *, timeout=8):
    code, body = request(path, payload, timeout=timeout)
    require(code == 200, "A required preview endpoint failed.")
    return json.loads(body)


def health():
    code, markup = request("/")
    require(code == 200 and b"VIOLETT" in markup.upper(), "Prime dashboard health check failed.")
    stop = checked_json("/api/prompt", {"prompt": "Stop speaking", "mute_speech": True}, timeout=60)
    hello = checked_json("/api/prompt", {"prompt": "Hello", "mute_speech": True}, timeout=60)
    for reply in (hello, stop):
        require(reply.get("status") == "ok" and reply.get("mute_speech") is True and
                reply.get("audio_b64") is None, "Prime silent conversation health check failed.")
    require(stop.get("reply") == "" and isinstance(hello.get("reply"), str) and
            hello["reply"].casefold().startswith("hi, mark"), "Prime greeting or stop behavior changed.")
    started = time.perf_counter()
    spoken = checked_json("/api/prompt", {"prompt":"Hello", "mute_speech":False}, timeout=60)
    elapsed_ms = round((time.perf_counter() - started)*1000, 1)
    require(spoken.get("status") == "ok" and spoken.get("mute_speech") is False and
            spoken.get("reply") == hello["reply"] and isinstance(spoken.get("audio_b64"), str),
            "Local greeting did not return matching speech and audio.")
    try:
        pcm = base64.b64decode(spoken["audio_b64"], validate=True)
    except (ValueError, binascii.Error):
        raise Refused("Local greeting returned invalid audio.") from None
    # Both versions expose raw signed little-endian mono PCM at 24 kHz through
    # this endpoint. It has no sample-rate header. Reject containers, partial
    # samples, silence, a lone click and constant offsets before keeping counts.
    require(len(pcm) >= 4800 and len(pcm) % 2 == 0 and not pcm.startswith((b"RIFF", b"OggS", b"fLaC", b"ID3")),
            "Local greeting did not return a complete raw PCM utterance.")
    samples = memoryview(pcm).cast("h")
    require(sum(v >= 160 for v in samples) >= 120 and sum(v <= -160 for v in samples) >= 120,
            "Local greeting did not contain audible speech.")
    return {"dashboard": True, "silent_stop": True, "identity_greeting": True, "local_audio": True,
            "local_audio_bytes": len(pcm), "local_audio_duration_ms": round(len(samples)/24, 1),
            "local_audio_response_ms": elapsed_ms}


def hub_process(pid):
    proc = psutil.Process(pid)
    cmd = proc.cmdline()
    require(os.path.samefile(proc.exe(), sys.executable) and cmd[1:] == ARGS and
            os.path.samefile(proc.cwd(), ROOT), "Preview process identity does not match the expected runtime.")
    return proc


def owner():
    listeners = [c for c in psutil.net_connections(kind="tcp") if c.laddr and
                 c.laddr.port == PORT and c.status == psutil.CONN_LISTEN]
    require(len(listeners) == 1 and listeners[0].pid and listeners[0].laddr.ip == "127.0.0.1",
            "Expected exactly one loopback preview listener.")
    return hub_process(listeners[0].pid)


def socket_peers(proc):
    connections = psutil.net_connections(kind="tcp")
    sockets = [c for c in connections if c.laddr and c.laddr.port == PORT and
               c.status not in {psutil.CONN_LISTEN, psutil.CONN_TIME_WAIT, psutil.CONN_CLOSE}]
    require(owner() == proc, "The original preview listener changed.")
    peers = []
    for sock in sockets:
        if sock.pid != proc.pid or sock.status != psutil.CONN_ESTABLISHED or not sock.raddr or sock.raddr.ip != "127.0.0.1":
            return None
        peer = next((c for c in connections if c.laddr == sock.raddr and c.raddr == sock.laddr), None)
        if peer is None or not peer.pid:
            return None
        try:
            client = psutil.Process(peer.pid)
            if client.name().lower() not in {"opera.exe","msedge.exe","chrome.exe","chatgpt.exe","firefox.exe","codex.exe"}:
                return None
            peers.append((sock.raddr.port, client.pid, client.create_time()))
        except psutil.Error:
            return None
    return tuple(sorted(peers))


def websocket_log_quiet(path, pid, ports):
    # Require the start of this process's log. A rotated/truncated log cannot
    # establish that an old browser connection never upgraded to a WebSocket.
    if not path.is_file() or path.stat().st_size > 8 * 1024 * 1024:
        return False
    contents = path.read_bytes().decode("utf-8", errors="replace")
    last_pid = list(re.finditer(r"Started server process \[(\d+)\]", contents))
    if not last_pid or int(last_pid[-1].group(1)) != pid:
        return False
    lifetime = contents[last_pid[-1].end():]
    accepts = [line for line in lifetime.splitlines() if "WebSocket" in line and "[accepted]" in line]
    matches = [re.search(r"(?:127\.0\.0\.1|::1):(\d+)", line) for line in accepts]
    if any(m is None for m in matches) or lifetime.count("connection open") > len(accepts):
        return False
    return not ports.intersection(int(m.group(1)) for m in matches)


def single_legacy_worker(pid):
    # The old SQLite counter is shared. A second local hub could advance it
    # while this one is busy. Only use this signal for a single hosting process.
    for p in psutil.process_iter(["pid","name"]):
        if p.pid == pid or (p.info["name"] or "").lower() not in {"python.exe","pythonw.exe"}:
            continue
        try:
            args = [arg.casefold() for arg in p.cmdline()[1:]]
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied:
            return False
        if any(arg.endswith(("violett_server.py","violett_server:app","violett_daemon.py")) for arg in args):
            return False
    return True


def application_idle(legacy):
    code, body = request("/api/genesis/idle", timeout=3)
    if legacy and code == 404:
        return True
    if code != 200:
        return False
    idle = json.loads(body)
    return idle.get("idle") is True and idle.get("foreground_sessions") == 0 and idle.get("active_requests") == 0


def wait_idle(proc, legacy, timeout=25):
    end = time.monotonic() + timeout
    streak = 0
    last_peers = None
    starting_calls = None
    unique_host = None
    while time.monotonic() < end:
        peers = socket_peers(proc)
        app_quiet = application_idle(legacy)
        quiet = app_quiet and (peers == () if legacy else owner() == proc)
        if app_quiet and legacy and peers:
            if unique_host is None:
                unique_host = single_legacy_worker(proc.pid)
            if unique_host and websocket_log_quiet(LOGS / "violett-preview-hub.err.log", proc.pid, {p[0] for p in peers}):
                status = checked_json("/api/sandbox/evolution")
                calls = status.get("calls")
                same_clients = last_peers == peers and type(calls) is int and starting_calls is not None
                if same_clients and calls >= starting_calls + 2 and status.get("enabled") is True:
                    return
                if not same_clients:
                    starting_calls = calls if type(calls) is int else None
        last_peers = peers
        streak = streak + 1 if quiet else 0
        if streak >= 3:
            return
        time.sleep(0.5)
    raise Refused("A foreground session or request may be active. Preview was left running.")


def signal_console(pid, birth, version):
    """Dedicated helper process. Never broadcast to a shared console."""
    proc = hub_process(pid)
    require(proc.create_time() == birth, "The preview process changed before shutdown.")
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.FreeConsole()
    require(k.AttachConsole(pid), "The preview console cannot be attached safely.")
    try:
        members = (ctypes.c_uint32 * 64)()
        count = k.GetConsoleProcessList(members, len(members))
        require(count == 2 and set(members[:count]) == {pid, os.getpid()},
                "The preview console is shared. Shutdown refused.")
        require(k.SetConsoleCtrlHandler(None, True), "Cannot isolate the shutdown signal.")
        if version == "boot":
            require(port_unoccupied(), "A connection appeared on the preview port during startup recovery.")
        else:
            wait_idle(proc, version == "legacy", timeout=25)
        require(k.GenerateConsoleCtrlEvent(0, 0), "Graceful preview shutdown failed.")
        time.sleep(0.3)
    finally:
        k.FreeConsole()


def graceful_stop(proc, legacy, boot=False):
    if not boot:
        wait_idle(proc, legacy)
    check = subprocess.run([sys.executable, "-B", "-m", "tools.genesis_rollout", "_signal",
                            str(proc.pid), str(proc.create_time()), "boot" if boot else "legacy" if legacy else "genesis"], cwd=ROOT,
                           capture_output=True, timeout=40)
    require(check.returncode == 0, "Safe graceful shutdown was refused.")
    proc.wait(timeout=35)


def port_unoccupied():
    return not any(c.laddr and c.laddr.port == PORT and c.status not in {psutil.CONN_TIME_WAIT, psutil.CONN_CLOSE}
                   for c in psutil.net_connections(kind="tcp"))


def spawn_hub(env):
    settings = subprocess.STARTUPINFO()
    settings.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    settings.wShowWindow = subprocess.SW_HIDE
    with (LOGS / "violett-preview-hub.out.log").open("ab") as out, (LOGS / "violett-preview-hub.err.log").open("ab") as err:
        child = subprocess.Popen([sys.executable, *ARGS], cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                                 stdout=out, stderr=err, creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=settings)
    return child


def wait_started(child, timeout=100):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        require(child.poll() is None, "The preview process exited during startup.")
        try:
            proc = owner()
            if proc.pid == child.pid and request("/", timeout=3)[0] == 200:
                return proc
        except (Refused, OSError, psutil.Error):
            pass
        time.sleep(0.5)
    raise Refused("Preview did not become healthy before the startup deadline.")


def check_compute(snapshot):
    gpu = snapshot.get("gpu") or {}
    limits = (snapshot.get("inference") or {}).get("limits") or {}
    temp, max_temp = gpu.get("temp_c"), limits.get("max_temperature_c")
    free, min_free = gpu.get("free_vram_mb"), limits.get("min_free_vram_mb")
    require(all(isinstance(n, (int,float)) for n in (temp,max_temp,free,min_free)),
            "Required GPU or admission-limit telemetry is unavailable.")
    require(temp < max_temp and free >= min_free and limits.get("external_api_cents") == 0,
            "The preview exceeded its compute or external API limits.")


def control(action, **fields):
    from violett.genesis.api import operator_token

    code, body = request("/api/genesis/control", {"action": action, **fields},
                         headers={"X-Genesis-Token": operator_token(STATE), "Origin": BASE})
    require(code == 200, "The authenticated preview supervisor refused the control.")
    return json.loads(body)


def emergency(ledger):
    try:
        control("emergency_stop")
        return
    except (OSError, Refused, ValueError):
        pass
    if ledger.path.is_file():
        ledger.control("emergency_stop")


def voice_probe(folder, name, repeats, gated=False):
    output = folder / (name + ".json")
    gate = ["--ready-file", str(folder / "campaign-on.ready"), "--start-file",
            str(folder / "campaign-on.start"), "--gate-timeout", "120"] if gated else []
    child = subprocess.Popen([sys.executable, "-B", "-m", "tools.genesis_voice_bench",
                              "--directory", str(STATE), "--port", str(PORT), "--repeats", str(repeats),
                              "--label", name, "--output", str(output), *gate], cwd=ROOT, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=subprocess.CREATE_NO_WINDOW)
    return child, output


def probe_result(child, output, repeats):
    require(child.wait(timeout=220) == 0, "The protected voice benchmark failed.")
    result = json.loads(output.read_bytes())["summary"]
    require(result["successful"] == result["trials"] == repeats and
            all(isinstance(result.get(k), (int, float)) and result[k] > 0 for k in
                ("first_browser_output_ms_p50", "first_browser_output_ms_p95")),
            "The protected voice benchmark did not verify every browser output.")
    return result


def voice_regression(before, after):
    for key in ("first_browser_output_ms_p50", "first_browser_output_ms_p95"):
        if after[key] - before[key] > 150 and after[key] > 1.25 * before[key]:
            return True
    return False


def run_campaign(ledger, folder, before, on_start, timeout=5700):
    initial = checked_json("/api/genesis")
    require(initial.get("inference", {}).get("model_available") is True, "Local Qwen is unavailable.")
    check_compute(initial)
    require(initial.get("baseline", {}).get("prime_source_sha256") == PIN, "Preview baseline is not pinned to Prime.")
    probe = voice_probe(folder, "campaign-on", 3, gated=True)
    until_ready = time.monotonic() + 45
    while (not (folder / "campaign-on.ready").exists() and probe[0].poll() is None
           and time.monotonic() < until_ready):
        time.sleep(0.1)
    ready = (folder / "campaign-on.ready").exists()
    probe_started = None
    while_active = None
    busy_samples = []
    worker_samples = []
    until = time.monotonic() + timeout
    try:
        campaign = control("start", mode="qwen")["id"]
        on_start(campaign)
        ledger.record_verification(campaign, "Prime voice with Genesis idle", before or {"measurement_available":False})
        while time.monotonic() < until:
            snapshot = checked_json("/api/genesis")
            row = next((c for c in snapshot["campaigns"] if c["id"] == campaign), None)
            require(row and row.get("mode") == "qwen" and row.get("baseline", {}).get("prime_source_sha256") == PIN,
                    "The watched campaign was replaced or lost.")
            check_compute(snapshot)
            require(all(arm["api_cents"] == 0 for arm in row["usage"].values()), "External spend was detected.")
            status = row["status"]
            inference = snapshot["inference"]
            if ready and probe_started is None and status == "running" and inference["queue"]["active"] == "genesis":
                at_start = dict(inference["genesis"])
                (folder / "campaign-on.start").touch(exist_ok=False)
                probe_started = time.monotonic()
            if probe is not None and probe_started is not None:
                if snapshot["workers"]:
                    worker_samples.append(time.time())
                if inference["queue"]["active"] == "genesis":
                    busy_samples.append(time.time())
                if probe[0].poll() is not None:
                    finished_probe, probe = probe, None
                    try:
                        while_active = probe_result(*finished_probe, 3)
                    except (Refused, OSError, ValueError):
                        ledger.record_verification(campaign, "Foreground measurement incomplete", {"complete":False})
                        continue
                    trials = json.loads(finished_probe[1].read_bytes())["trials"]
                    def overlaps(points):
                        return sum(any(t["started_unix"] <= p <= t["finished_unix"] for p in points) for t in trials)
                    ledger.record_verification(campaign, "Prime voice during Genesis campaign", while_active)
                    n_active = sum(row["started"] <= t["started_unix"] <= (row["finished"] or time.time()) for t in trials)
                    ledger.record_verification(campaign, "Foreground measurement overlap", {
                        "genesis_slot_active_at_start_signal": True, "campaign_active_at_probe_finish": status == "running",
                        "trials_with_active_campaign": n_active,
                        "trials_with_sampled_worker": overlaps(worker_samples),
                        "trials_with_sampled_genesis_inference": overlaps(busy_samples),
                        "new_calls_during_probe_window": inference["genesis"]["calls"] - at_start["calls"],
                        "new_preemptions_during_probe_window": inference["genesis"]["preemptions"] - at_start["preemptions"],
                        "p50_output_delta_ms": while_active["first_browser_output_ms_p50"] - before["first_browser_output_ms_p50"] if before else None,
                        "p95_output_delta_ms": while_active["first_browser_output_ms_p95"] - before["first_browser_output_ms_p95"] if before else None,
                    })
                    require(not (before and n_active == len(trials) and voice_regression(before, while_active)),
                            "Foreground voice exceeded the provisional regression threshold.")
            if status in {"completed","cancelled","failed"} and (probe_started is None or probe is None or time.monotonic()-probe_started > 220):
                if while_active is None:
                    ledger.record_verification(campaign, "Foreground comparison inconclusive", {
                        "probe_ready_before_campaign": ready, "inference_slot_observed": probe_started is not None})
                ledger.export_report(campaign)
                return campaign, status
            require(status in {"queued","running","paused","completed","failed","cancelled"}, "Unknown campaign state.")
            time.sleep(0.25 if while_active is None else 2)
        control("stop")
        ledger.record_verification(campaign, "External campaign deadline reached", {"stopped":True})
        ledger.export_report(campaign)
        return campaign, "watchdog deadline"
    except BaseException:
        emergency(ledger)
        raise
    finally:
        if probe is not None and probe[0].poll() is None:
            # Only our dedicated benchmark is allowed to finish its ephemeral socket.
            # An operator's browser or microphone is never closed by this process.
            try:
                probe[0].wait(timeout=220)
            except subprocess.TimeoutExpired:
                probe[0].terminate()
                probe[0].wait(timeout=10)


def capture_configuration():
    proc = owner()
    config = proc.environ()
    require(config.get("VIOLETT_NATIVE_PORT") == "8081", "The running hub has a different native-engine port.")
    require(not config.get("VIOLETT_STATE_DIR") or Path(config["VIOLETT_STATE_DIR"]).resolve() == STATE.parent,
            "The running hub uses a different state directory.")
    return proc, config


@contextmanager
def rollout_lock():
    import msvcrt

    folder = STATE / "rollouts"
    require(folder.resolve() == folder, "The rollout state path is redirected.")
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "operator.lock").open("a+b") as lock:
        if lock.tell() == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise Refused("Another external rollout watchdog is active.") from None
        try:
            yield folder
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def test_fingerprint():
    files = candidate_files(ROOT)
    files.update({p.relative_to(ROOT).as_posix(): digest(source_file(ROOT, p.relative_to(ROOT).as_posix()))
                  for p in (ROOT / "tests").rglob("*.py")})
    return digest(encoded(files))


def verify_tests(folder):
    before = test_fingerprint()
    result = subprocess.run([sys.executable, "-B", "-m", "tools.genesis_regression"], cwd=ROOT)
    require(result.returncode == 0 and test_fingerprint() == before, "Regression tests failed or their inputs changed.")
    atomic_file(folder / "tests-passed.json", encoded({"tested": before, "at": time.time()}))
    return {"tests": "passed", "candidate": digest(encoded(candidate_files(ROOT)))}


def write_status(folder, record, stage, **info):
    record.update(info, stage=stage, updated=time.time())
    atomic_file(folder / "status.json", encoded(record))


def inspect_sources():
    baseline_sources(ROOT, ARCHIVE)
    files = candidate_files(ROOT)
    return {"baseline": PIN, "candidate": digest(encoded(files)), "rollback_scope": list(RESTORE_FILES)}


def fetch_verified_tests(folder, candidate):
    path = folder / "tests-passed.json"
    require(path.is_file(), "Run the full regression check before this rollout.")
    receipt = json.loads(path.read_bytes())
    require(0 <= time.time() - receipt["at"] <= 3600 and receipt["tested"] == test_fingerprint(),
            "The regression receipt is stale or the tested files changed.")
    require(digest(encoded(candidate_files(ROOT))) == candidate, "The candidate hash differs from the reviewed source.")


def rollout(folder, candidate):
    from violett.genesis.store import GenesisStore

    fetch_verified_tests(folder, candidate)
    originals = baseline_sources(ROOT, ARCHIVE)
    files = candidate_files(ROOT)
    require(any(files[n] != digest(originals[n]) for n in RESTORE_FILES), "Prime has no reviewed changes to deploy.")
    ledger = GenesisStore(STATE / "genesis.db")
    if ledger.path.exists():
        existing = ledger.snapshot()
        require(existing["control"]["mode"] in {"ready","stopped"} and not existing["workers"],
                "Another Genesis campaign or an emergency latch is active.")
    previous, env = capture_configuration()
    require(request("/api/genesis/idle")[0] == 404, "This deployment expects the original preview application.")
    wait_idle(previous, True)
    old_health = health()
    run_dir = folder / uuid.uuid4().hex
    run_dir.mkdir()
    record = {"baseline": PIN, "candidate": candidate, "before": old_health, "old_pid": previous.pid,
              "target_port": PORT, "reviewed_archive_sha256": seal_reviewed_changes(ROOT, run_dir, files),
              "rollback_sources": {n: files[n] for n in RESTORE_FILES}}
    def stage(label, **info):
        write_status(run_dir, record, label, **info)
    stage("waiting for idle")
    fetch_verified_tests(folder, candidate)
    graceful_stop(previous, True)
    child = None
    try:
        stage("starting preview")
        child = spawn_hub(env)
        current = wait_started(child)
        stage("checking preview", new_pid=current.pid, after=health())
        wait_idle(current, False)
        require(checked_json("/api/genesis")["control"]["mode"] in {"ready","stopped"}, "An unexpected campaign was active.")
        # Warm model loading and browser output outside the measured three-trial comparison.
        try:
            probe_result(*voice_probe(run_dir, "warm-up", 1), 1)
            before = probe_result(*voice_probe(run_dir, "prime-only", 3), 3)
        except (Refused, OSError, ValueError, subprocess.TimeoutExpired):
            before = None
        stage("starting campaign", prime_voice=before)
        def campaign_started(cid):
            stage("monitoring campaign", campaign_id=cid)
            ledger.record_verification(cid, "Prime health before restart", record["before"])
            ledger.record_verification(cid, "Prime health after restart", record["after"])
        campaign, research = run_campaign(ledger, run_dir, before, campaign_started)
        wait_idle(current, False, timeout=45)
        final_health = health()
        ledger.record_verification(campaign, "Prime health after campaign", final_health)
        ledger.export_report(campaign)
        stage("completed", research=research, completed_health=final_health)
        return {"stage": "completed", "research": research, "campaign": campaign, "receipt": str(run_dir / "status.json")}
    except BaseException as exc:
        stage("rollback requested", error=str(exc) if isinstance(exc, Refused) else type(exc).__name__)
        try:
            emergency(ledger)
        except Exception:
            stage("rollback requested", emergency_latch="unavailable")
        try:
            if child is not None and child.poll() is None:
                boot = port_unoccupied()
                current = hub_process(child.pid) if boot else owner()
                require(current.pid == child.pid, "The candidate preview listener changed; manual recovery is required.")
                # A booting app can serve the dashboard before the supervisor is ready.
                # Require positive idle evidence from its own endpoint before touching it.
                graceful_stop(current, False, boot=boot)
            require(port_unoccupied(), "The preview port has another listener or connection.")
            stage("restoring source")
            restore_sources(ROOT, originals, files)
            stage("starting previous hub")
            restored = wait_started(spawn_hub(env))
            require(request("/api/genesis/idle")[0] == 404, "Restored preview unexpectedly contains Genesis.")
            restored_health = health()
            stage("rolled back", restored_pid=restored.pid, restored_health=restored_health)
            if record.get("campaign_id") and ledger.path.is_file():
                ledger.record_verification(record["campaign_id"], "Prime health after rollback", restored_health)
                ledger.flush_report()
        except BaseException as recovery:
            stage("recovery requires operator", recovery_error=str(recovery) if isinstance(recovery, Refused) else type(recovery).__name__)
            raise Refused(f"Recovery requires operator attention. Receipt: {run_dir / 'status.json'}") from None
        raise Refused(f"Preview returned to the verified previous hub. Receipt: {run_dir / 'status.json'}") from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("inspect", help="Verify backup and show reviewable candidate hash without accessing the running hub")
    commands.add_parser("verify", help="Run the full test directory and bind its successful receipt to this candidate")
    commands.add_parser("status", help="Read the latest external watchdog receipt without opening the hub")
    run = commands.add_parser("run", help="Deploy the reviewed preview and watch one Qwen campaign, with automatic rollback")
    run.add_argument("--candidate", required=True)
    run.add_argument("--approved", action="store_true", help="Attest the local operator authorized this preview rollout")
    sig = commands.add_parser("_signal", help=argparse.SUPPRESS)
    sig.add_argument("pid", type=int)
    sig.add_argument("birth", type=float)
    sig.add_argument("version", choices=["legacy","genesis","boot"])
    args = parser.parse_args(argv)
    require(os.name == "nt", "The external preview watchdog requires Windows.")
    if args.command == "_signal":
        signal_console(args.pid, args.birth, args.version)
        return
    if args.command == "inspect":
        result = inspect_sources()
    elif args.command == "status":
        receipts = sorted((STATE / "rollouts").glob("*/status.json"), key=lambda p: p.stat().st_mtime)
        result = json.loads(receipts[-1].read_bytes()) if receipts else {"stage": "no rollout recorded"}
    else:
        if args.command == "run":
            require(args.approved, "Explicit approval is required for this live preview operation.")
        with rollout_lock() as folder:
            if args.command == "verify":
                result = verify_tests(folder)
            else:
                result = rollout(folder, args.candidate)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except Refused as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
    except Exception as exc:
        print(f"Watchdog stopped safely: {type(exc).__name__}", file=sys.stderr)
        sys.exit(1)
