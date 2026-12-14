"""Own the loopback Prime process for the current-user Windows scheduled task."""

import ctypes
from ctypes import wintypes
from contextlib import contextmanager
from datetime import datetime, timezone
import http.client
import json
import logging
from logging.handlers import RotatingFileHandler
import msvcrt
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time


REPO_ROOT = Path(__file__).resolve().parents[2]
LEGACY_PORTS = {8765, 8766}
STARTUP_GRACE_SECONDS = 90
SHUTDOWN_GRACE_SECONDS = 40
POLL_SECONDS = 3
LOGGER = logging.getLogger("violett.host")


class JobBasicLimits(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class JobExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", JobBasicLimits),
        ("IoInfo", ctypes.c_uint64 * 6),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class ProcessJob:
    """Terminate the owned process tree if the supervisor itself is terminated."""

    def __enter__(self):
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.create = kernel.CreateJobObjectW
        self.create.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        self.create.restype = wintypes.HANDLE
        self.configure = kernel.SetInformationJobObject
        self.configure.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        self.configure.restype = wintypes.BOOL
        self.assign = kernel.AssignProcessToJobObject
        self.assign.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        self.assign.restype = wintypes.BOOL
        self.close = kernel.CloseHandle
        self.close.argtypes = [wintypes.HANDLE]
        self.close.restype = wintypes.BOOL
        self.handle = self.create(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = JobExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.configure(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            error = ctypes.WinError(ctypes.get_last_error())
            self.close(self.handle)
            raise error
        return self

    def add(self, process):
        # Popen keeps the original process handle open through assignment, even if
        # the child exits before Windows has added it to the job.
        if not self.assign(self.handle, wintypes.HANDLE(int(process._handle))):
            raise ctypes.WinError(ctypes.get_last_error())

    def __exit__(self, *_):
        self.close(self.handle)


@contextmanager
def host_lock(path):
    with path.open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            yield False
        else:
            yield True


def configure_log(path):
    handler = RotatingFileHandler(path, maxBytes=1_048_576, backupCount=4, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)sZ [%(levelname)s] %(message)s"))
    handler.formatter.converter = time.gmtime
    LOGGER.addHandler(handler)
    LOGGER.setLevel(logging.INFO)
    LOGGER.propagate = False


def listener_exists(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.4):
            return True
    except OSError:
        return False


def live(port, run_id):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request("GET", "/health/live", headers={"Connection": "close"})
        with connection.getresponse() as response:
            if response.status != 200:
                return False
            payload = json.loads(response.read(4096))
            return isinstance(payload, dict) and payload.get("run_id") == run_id
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        return False
    finally:
        connection.close()


class Supervisor:
    def __init__(self, config_path):
        self.directory = config_path.parent
        self.stop_request = self.directory / "stop.request"
        self.config = json.loads(config_path.read_text(encoding="utf-8-sig"))
        self.port = int(self.config["port"])
        if not 1024 <= self.port <= 65535:
            raise ValueError("invalid port")
        self.process = None
        self.run_id = None
        self.child_stop = None

    def status(self, state, **details):
        data = {
            "state": state,
            "updated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "supervisor_pid": os.getpid(),
            "server_pid": self.process.pid if self.process else None,
            "run_id": self.run_id,
            "port": self.port,
            **details,
        }
        destination = self.directory / "status.json"
        temporary = destination.with_suffix(".tmp")
        temporary.write_text(json.dumps(data) + "\n", encoding="utf-8")
        for attempt in range(3):
            try:
                temporary.replace(destination)
                return
            except PermissionError:
                # Status may be read by a Windows client during the rename.
                time.sleep(0.05 * (attempt + 1))
        LOGGER.warning("Status snapshot was busy")

    def launch(self, job):
        self.run_id = secrets.token_hex(16)
        self.child_stop = self.directory / f"stop-{self.run_id}.request"
        environment = os.environ.copy()
        environment.update({
            "VIOLETT_PRIME_PORT": str(self.port),
            "VIOLETT_PRIME_RUN_ID": self.run_id,
            "VIOLETT_PRIME_STOP_FILE": str(self.child_stop),
            "VIOLETT_PRIME_REMOTE_ORIGIN": self.config.get("remote_origin", ""),
            "VIOLETT_PRIME_REMOTE_LOGIN": self.config.get("remote_login", ""),
            "VIOLETT_PRIME_LOG_PATH": str(self.directory / "prime-server.log"),
        })
        # Native libraries and the legacy application can emit prompt text or
        # machine paths. Only explicit, sanitized events go to host log files.
        self.process = subprocess.Popen(
            [sys.executable, "-E", "-s", "-B", "-m", "violett.prime_app"],
            cwd=REPO_ROOT,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            job.add(self.process)
        except OSError:
            self.process.kill()
            self.process.wait()
            raise
        self.status("starting")
        LOGGER.info("Prime server started (pid %d, port %d)", self.process.pid, self.port)

    def shutdown_child(self):
        if self.process is None:
            return
        try:
            if self.process.poll() is None:
                self.status("stopping")
                self.child_stop.touch()
                try:
                    self.process.wait(timeout=SHUTDOWN_GRACE_SECONDS)
                except subprocess.TimeoutExpired:
                    LOGGER.warning("Prime server exceeded its shutdown grace period; terminating its process")
                    self.process.kill()
                    self.process.wait(timeout=10)
            LOGGER.info("Prime server exited (pid %d, exit %d)", self.process.pid, self.process.returncode)
        finally:
            if self.child_stop:
                self.child_stop.unlink(missing_ok=True)
            self.process = self.run_id = self.child_stop = None

    def wait_for_stop(self, seconds):
        deadline = time.monotonic() + seconds
        while not self.stop_request.exists() and time.monotonic() < deadline:
            time.sleep(min(0.25, max(0, deadline - time.monotonic())))
        return self.stop_request.exists()

    def watch(self):
        started_at = time.monotonic()
        healthy_since = None
        missed = 0
        while not self.stop_request.exists():
            if self.process.poll() is not None:
                LOGGER.warning("Prime server stopped unexpectedly (exit %d)", self.process.returncode)
                break
            if any(listener_exists(port) for port in LEGACY_PORTS - {self.port}):
                LOGGER.warning("Another Prime listener appeared on a legacy port; yielding the host")
                break
            if live(self.port, self.run_id):
                if healthy_since is None:
                    healthy_since = time.monotonic()
                    LOGGER.info("Prime liveness confirmed (pid %d)", self.process.pid)
                    self.status("online")
                missed = 0
            else:
                missed += 1
                if healthy_since is not None and missed >= 3:
                    LOGGER.warning("Prime missed three consecutive liveness checks")
                    break
                if healthy_since is None and time.monotonic() - started_at >= STARTUP_GRACE_SECONDS:
                    LOGGER.warning("Prime did not become live within %d seconds", STARTUP_GRACE_SECONDS)
                    break
            self.wait_for_stop(POLL_SECONDS)
        return healthy_since is not None and time.monotonic() - healthy_since >= 60

    def run(self, job):
        delay = 2
        self.status("starting")
        while not self.stop_request.exists():
            conflicts = [port for port in sorted(LEGACY_PORTS | {self.port}) if listener_exists(port)]
            if conflicts:
                LOGGER.warning("Existing loopback listener prevents starting Prime (ports %s)", conflicts)
                self.status("port-in-use", conflicting_ports=conflicts, retry_seconds=delay)
            else:
                self.launch(job)
                stable = self.watch()
                self.shutdown_child()
                if stable:
                    delay = 2
                if not self.stop_request.exists():
                    LOGGER.info("Recovering Prime server in %d seconds", delay)
                    self.status("recovering", retry_seconds=delay)
            self.wait_for_stop(delay)
            delay = min(60, delay * 2)


def main(config_path):
    directory = config_path.parent
    with host_lock(directory / "host.lock") as owns_lock:
        if not owns_lock:
            return 0
        configure_log(directory / "host.log")
        LOGGER.info("Prime supervisor started (pid %d)", os.getpid())
        supervisor = None
        failed = False
        try:
            supervisor = Supervisor(config_path)
            with ProcessJob() as job:
                try:
                    supervisor.run(job)
                finally:
                    supervisor.shutdown_child()
        except KeyboardInterrupt:
            LOGGER.info("Prime supervisor received a console stop")
        except Exception as error:
            # Avoid recording exception arguments that may include private paths.
            LOGGER.error("Prime supervisor failed (%s)", type(error).__name__)
            failed = True
        finally:
            if supervisor:
                supervisor.status("failed" if failed else "stopped")
        LOGGER.info("Prime supervisor stopped")
        return int(failed)


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]).resolve(strict=True)))
