"""Run only under a dedicated Windows standard account, Python 3.11 x64 -I."""

import argparse
import ctypes
import http.client
import json
import os
import queue
import runpy
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import tomllib
from contextlib import closing, suppress
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import releases
from releases import Refused, check, hex_id, version
from slots import Slots, command, environment, local
from state import Slot, State

CONTROLLER = HERE.parents[1]
VERSION = tomllib.loads((HERE / "pyproject.toml").read_text())["project"]["version"]
POLL = 3600
HEALTH_TIMEOUT = 120
FAILURES = (
    Refused,
    OSError,
    sqlite3.Error,
    http.client.HTTPException,
    ValueError,
    subprocess.SubprocessError,
)


def reason(error):
    return str(error) if isinstance(error, Refused) else "update_failed"


def status(phase, reason=None, release=None):
    return {"phase": phase, "reason": reason, "offer": release.offer if release else None}


class Child:
    """Hold the sole kill-on-close Job handle and share only the private listener."""

    def __init__(self, slots, slot, initial, listener):
        path = slots.verify(slot.name, slot.release)
        job_class = runpy.run_path(str(CONTROLLER / "services/lab-agent/lab_agent/windows.py"))[
            "Job"
        ]
        self.job = job_class()
        self.events = queue.Queue(maxsize=16)
        fields = slot.release.fields
        try:
            self.process = subprocess.Popen(
                [
                    str(local(CONTROLLER / ".venv/Scripts/python.exe")),
                    "-I",
                    "-B",
                    "-u",
                    str(HERE / "child.py"),
                ],
                cwd=path,
                env=environment(slots.git),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            self.reader = threading.Thread(target=self._read, daemon=True)
            self.reader.start()
            self.send(
                {
                    "job": self.job.name,
                    "slot": slot.name,
                    "version": fields["version"],
                    "commit": fields["commit"],
                    "min_mac": fields["min_mac"],
                    "supervisor_version": VERSION,
                    "status": initial,
                }
            )
            deadline = time.monotonic() + 20
            while (ready := self.next()) is None:
                check(time.monotonic() < deadline, "agent_timeout")
            check(
                ready.keys() == {"pid"} and type(ready["pid"]) is int and 0 < ready["pid"] < 2**32,
                "invalid_event",
            )
            self.send({"listener": listener.share(ready["pid"]).hex()})
        except BaseException:
            self.job.close()
            if hasattr(self, "process"):
                self.process.kill()
                self.process.wait()
            raise

    def _read(self):
        try:
            while raw := self.process.stdout.readline(1024):
                check(raw.endswith(b"\n"), "invalid_event")
                self.events.put_nowait(releases.parse(raw))
        except (OSError, ValueError, Refused, queue.Full):
            pass
        finally:
            self.events.put(None)

    def send(self, message):
        self.process.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode())
        self.process.stdin.flush()

    def report(self, current, *, reset=False):
        self.send({"status": current, "reset": reset})

    def next(self):
        check(self.process.poll() is None, "agent_exited")
        try:
            event = self.events.get(timeout=1)
        except queue.Empty:
            return None
        check(type(event) is dict, "agent_exited")
        return event

    def close(self):
        try:
            if self.process.poll() is None:
                try:
                    self.send({"stop": True})
                    self.process.wait(12)
                except (OSError, subprocess.TimeoutExpired):
                    pass
        finally:
            self.job.close()
            try:
                self.process.wait(5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
            self.reader.join(2)
            self.process.stdin.close()
            self.process.stdout.close()


def confirm(child, release, mac):
    """A listening port or local process alone cannot authorize activation."""
    deadline = time.monotonic() + HEALTH_TIMEOUT
    first = None
    challenge = None
    preparing = False
    while time.monotonic() < deadline:
        proof = child.next()
        if proof is None:
            continue
        if preparing and proof == {"event": "ready", "challenge": challenge}:
            return
        check(
            hex_id(proof.get("challenge"), 32)
            and proof
            == {
                "event": "handshake",
                "challenge": proof["challenge"],
                "protocol": 1,
                "commit": release.fields["commit"],
                "version": release.fields["version"],
                "mac": mac,
            },
            "handshake_mismatch",
        )
        if first is None:
            first, challenge = time.monotonic(), proof["challenge"]
        check(proof["challenge"] == challenge, "agent_restarted")
        if not preparing and time.monotonic() - first >= 4:
            child.send({"prepare": True})
            preparing = True
    raise Refused("handshake_timeout")


class Supervisor:
    def __init__(self, slots, state):
        self.slots = slots
        self.state = state
        self.child = None
        self.offer = None
        self.listener = None

    def install(self, expected):
        check(self.state.load("good") is None and not self.state.load("trial"), "already_installed")
        check(
            hex_id(expected, 40)
            and command(self.slots.git, self.slots.controller, "rev-parse", "HEAD").strip()
            == expected.encode()
            and not command(self.slots.git, self.slots.controller, "status", "--porcelain"),
            "controller_mismatch",
        )
        release = releases.discover(self.state.key)
        check(release and release.fields["commit"] == expected, "release_mismatch")
        slot = self.slots.stage(release, releases.download(release))
        self.state.install(Slot(slot, release))

    def boot(self, slot, initial):
        self.child = Child(self.slots, slot, initial, self.listener)

    def stop(self):
        if self.child:
            self.child.close()
            self.child = None

    def restore(self, cause="interrupted"):
        good = self.state.recover(cause)
        notice = self.state.channel()[3]
        self.boot(good, status("rolled_back", notice) if notice else status("idle"))

    def poll(self):
        self.offer = None
        notice = self.state.channel()[3]
        try:
            found = releases.discover(self.state.key)
            if found and self.state.consider(found):
                self.slots.dependencies(found)
                self.offer = found
                current = status("available", release=found)
            else:
                current = status("rolled_back", notice) if notice else status("idle")
        except FAILURES as exc:
            current = status("rolled_back", notice) if notice else status("error", reason(exc))
        self.child.report(current)

    def approve(self, event):
        try:
            check(
                self.offer
                and event.keys() == {"event", "id", "mac"}
                and event["event"] == "approve"
                and event["id"] == self.offer.id
                and version(event["mac"]) >= version(self.offer.fields["min_mac"]),
                "stale_offer",
            )
            self.offer = None
            # Re-resolve after the human confirmation. Never silently substitute
            # a newer release or use withdrawn, expired or replayed metadata.
            release = releases.discover(self.state.key)
            check(
                release and release.id == event["id"] and self.state.consider(release),
                "stale_offer",
            )
            name = self.slots.stage(release, releases.download(release))
            trial = Slot(name, release)
            good = self.state.load("good")
            self.slots.verify(good.name, good.release)  # still have a valid rollback
            self.state.begin(trial)
        except FAILURES as exc:
            self.child.report(status("error", reason(exc)), reset=True)
            return
        # Until commit(), a crash anywhere below selects only the previous good slot.
        self.stop()
        try:
            self.boot(trial, status("verifying"))
            confirm(self.child, release, event["mac"])
            self.state.commit()
        except FAILURES as exc:
            self.stop()
            self.restore(reason(exc))
            return
        try:
            self.child.report(status("idle"))
        except OSError:
            # The activation transaction already committed. Reopen exactly that
            # authenticated slot, never a newly discovered or unconfirmed one.
            self.stop()
            self.restore()

    def run(self):
        # Keep the port reserved during handoff. Never expose a gap in which a
        # different local listener could collect Tailscale Serve bearer requests.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            listener.bind(("127.0.0.1", 48731))
            listener.listen(8)
            self.listener = listener
            self._loop()

    def _loop(self):
        try:
            self.restore()
            next_poll = 0
            while True:
                if time.monotonic() >= next_poll:
                    self.poll()
                    next_poll = time.monotonic() + POLL
                event = self.child.next()
                if event and event.get("event") == "approve":
                    self.approve(event)
        finally:
            self.stop()


def check_volume(root, kernel):
    filesystem = ctypes.create_unicode_buffer(32)
    drive = ctypes.c_wchar_p(root.anchor)
    check(
        kernel.GetDriveTypeW(drive) == 3  # DRIVE_FIXED
        and kernel.GetVolumeInformationW(
            drive, None, 0, None, None, None, filesystem, len(filesystem)
        )
        and filesystem.value == "NTFS",
        "private_ntfs_required",
    )


def check_paired_journal(journal):
    """Called under the process lock before an agent may open the existing journal."""
    # A crash can leave a hot rollback journal. SQLite needs write access for
    # recovery even on the first SELECT. Never create a replacement database.
    for suffix in ("-journal", "-wal", "-shm"):
        with suppress(FileNotFoundError):
            local(journal.with_name(journal.name + suffix))
    with closing(sqlite3.connect(journal.as_uri() + "?mode=rw", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        check(
            db.execute("PRAGMA user_version").fetchone() == (1,)
            and db.execute(
                "SELECT 1 FROM pairing WHERE slot=1 AND length(verifier)=32"
            ).fetchone(),
            "paired_journal_required",
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("install", allow_abbrev=False).add_argument("--commit", required=True)
    actions.add_parser("run", allow_abbrev=False)
    args = parser.parse_args()
    check(
        sys.platform == "win32"
        and sys.version_info[:2] == (3, 11)
        and sys.flags.isolated
        and sys.maxsize > 2**32,
        "windows_python_311_x64_required",
    )
    check(not ctypes.windll.shell32.IsUserAnAdmin(), "standard_user_required")
    import msvcrt

    base = local(Path(os.environ["LOCALAPPDATA"]) / "VIOLETT")
    root = local(base / "LabSupervisor")
    check_volume(root, ctypes.windll.kernel32)
    check(
        CONTROLLER == root / "controller" and Path(sys.prefix) == HERE / ".venv",
        "dedicated_install_required",
    )
    key = local(HERE / "public-key.hex").read_text("ascii").strip()
    check(hex_id(key, 64) and int(key, 16) != 0, "signing_disabled")
    agent = local(base / "LabAgent")
    local(agent / "approval.json")
    journal = local(agent / "journal.sqlite3")
    # Hold the same OS lock as configure, serve and revoke, including between children.
    with local(agent / "lock").open("r+b") as lock:
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise Refused("agent_already_running") from None
        check_paired_journal(journal)
        (root / "slots").mkdir(exist_ok=True)
        slots = Slots(
            root / "slots", CONTROLLER, Path(os.environ["ProgramFiles"]) / "Git/cmd/git.exe"
        )
        database = root / "supervisor.sqlite3"
        if args.action == "run" or database.exists():
            local(database)
        with closing(State(database, key)) as state:
            service = Supervisor(slots, state)
            if args.action == "install":
                service.install(args.commit)
                print("Installed the verified Windows Agent. Start the supervisor with run.")
            else:
                print("Supervising the Windows Agent. Keep this console open.", flush=True)
                service.run()


if __name__ == "__main__":
    try:
        main()
    except FAILURES as exc:
        raise SystemExit(reason(exc)) from None
    except KeyboardInterrupt:
        print("Stopped.")
