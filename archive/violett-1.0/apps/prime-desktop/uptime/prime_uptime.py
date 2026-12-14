#!/usr/bin/env python3
"""Local Prime uptime monitor. Recovery requires an explicit pinned configuration."""

import argparse
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import time


HOST = '127.0.0.1'
PORT = 8766
HEALTH_PATH = '/health'
MAX_HEALTH_BYTES = 64 * 1024
RECOVERY_RESULTS = {'requested', 'launched', 'verification_failed', 'launch_failed', 'port_unavailable'}


@dataclass(frozen=True)
class Probe:
    state: str
    listener: str
    reason: str


def poll_health(timeout):
    """Read only the known health contract without persisting any response data."""
    connection = http.client.HTTPConnection(HOST, PORT, timeout=timeout)
    try:
        try:
            connection.connect()
        except ConnectionRefusedError:
            return Probe('unreachable', 'refused', 'connection_refused')
        except OSError:
            return Probe('unreachable', 'unknown', 'connect_error')

        connection.request('GET', HEALTH_PATH, headers={'Accept': 'application/json', 'Connection': 'close'})
        with connection.getresponse() as response:
            if response.status != 200:
                return Probe('unhealthy', 'connected', 'unexpected_http')
            if response.headers.get_content_type() != 'application/json':
                return Probe('unhealthy', 'connected', 'invalid_health')
            body = response.read(MAX_HEALTH_BYTES + 1)
            if len(body) > MAX_HEALTH_BYTES:
                return Probe('unhealthy', 'connected', 'invalid_health')
            payload = json.loads(body)
            if isinstance(payload, dict) and payload.get('status') == 'online' and payload.get('agent') == 'VIOLETT':
                return Probe('healthy', 'connected', 'healthy')
            return Probe('unhealthy', 'connected', 'invalid_health')
    except TimeoutError:
        return Probe('unhealthy', 'connected', 'health_timeout')
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        return Probe('unhealthy', 'connected', 'invalid_health')
    finally:
        connection.close()


class AlreadyRunning(Exception):
    pass


@contextmanager
def single_instance(status_file):
    """Keep the lock file in place so all invocations lock the same file."""
    lock_path = status_file.with_name(status_file.name + '.lock')
    with lock_path.open('a+b') as lock:
        lock.seek(0)
        if os.name == 'nt':
            import msvcrt

            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise AlreadyRunning from exc
        else:
            import fcntl

            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise AlreadyRunning from exc
        # Closing the descriptor unlocks it even when a poll raises.
        yield


def write_status(path, state):
    """Replace the JSON as a single operation after writing a complete sibling file."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix=path.name + '.', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(state, stream, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        for attempt in range(3):
            try:
                temporary.replace(path)
                return
            except PermissionError:
                if attempt == 2:
                    raise
                time.sleep(0.05)
    finally:
        if temporary is not None:
            with suppress(FileNotFoundError):
                temporary.unlink()


def local_absolute_path(value):
    if not isinstance(value, str) or not value or '\0' in value:
        raise ValueError('file paths must be nonempty strings')
    path = Path(value)
    if not path.is_absolute() or value.startswith(('\\\\', '//')):
        raise ValueError('recovery requires local absolute paths')
    if os.name == 'nt':
        import ctypes

        # DRIVE_FIXED and DRIVE_RAMDISK. A mapped remote drive is ineligible.
        if ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor)) not in (3, 6):
            raise ValueError('recovery requires a fixed local drive')
    return path


@dataclass(frozen=True)
class Recovery:
    argv: tuple[str, ...]
    cwd: Path
    required_files: dict[Path, str]
    refused_polls: int
    cooldown_seconds: int

    @classmethod
    def load(cls, config_file):
        configuration = json.loads(config_file.read_text(encoding='utf-8'))
        if not isinstance(configuration, dict) or set(configuration) - {
            'argv', 'cwd', 'required_files', 'refused_polls', 'cooldown_seconds'
        }:
            raise ValueError('invalid recovery configuration fields')

        argv = configuration.get('argv')
        if not isinstance(argv, list) or not argv or any(not isinstance(arg, str) or '\0' in arg for arg in argv):
            raise ValueError('argv must be a nonempty array of command arguments')
        executable = local_absolute_path(argv[0])
        cwd = local_absolute_path(configuration.get('cwd'))
        if os.name == 'nt' and executable.suffix.lower() != '.exe':
            raise ValueError('recovery executable must be an .exe file')

        fingerprints = configuration.get('required_files')
        if not isinstance(fingerprints, dict) or not fingerprints:
            raise ValueError('required_files must map absolute paths to SHA-256 fingerprints')
        required_files = {}
        for name, digest in fingerprints.items():
            if not isinstance(digest, str) or not re.fullmatch('[a-fA-F0-9]{64}', digest):
                raise ValueError('invalid SHA-256 fingerprint')
            path = local_absolute_path(name)
            if path in required_files:
                raise ValueError('duplicate fingerprint path')
            required_files[path] = digest.lower()
        if executable not in required_files:
            raise ValueError('the argv executable must be fingerprinted')

        polls = configuration.get('refused_polls', 3)
        cooldown = configuration.get('cooldown_seconds', 300)
        if type(polls) is not int or not 2 <= polls <= 30:
            raise ValueError('refused_polls must be between 2 and 30')
        if type(cooldown) is not int or not 60 <= cooldown <= 86400:
            raise ValueError('cooldown_seconds must be between 60 and 86400')
        return cls(tuple(argv), cwd, required_files, polls, cooldown)

    def files_match(self):
        try:
            if local_absolute_path(str(self.cwd.resolve(strict=True))) != self.cwd or not self.cwd.is_dir():
                return False
            for path, expected in self.required_files.items():
                if local_absolute_path(str(path.resolve(strict=True))) != path or not path.is_file():
                    return False
                with path.open('rb') as stream:
                    if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
                        return False
        except (OSError, ValueError):
            return False
        return True

    def launch(self):
        options = {'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' else {
            'start_new_session': True,
        }
        subprocess.Popen(self.argv, executable=self.argv[0], cwd=self.cwd, shell=False,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options)


def port_available(timeout):
    """Require a fresh refusal and a successful exclusive bind. Never close another listener."""
    try:
        with socket.create_connection((HOST, PORT), timeout=timeout):
            return False
    except ConnectionRefusedError:
        pass
    except OSError:
        return False

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reservation:
            if os.name == 'nt':
                reservation.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            reservation.bind((HOST, PORT))
            return True
    except OSError:
        return False


def previous_attempt(path):
    """Retain the cooldown across monitor restarts, without copying status text."""
    try:
        document = json.loads(path.read_text(encoding='utf-8'))
        if document['schema_version'] != 1 or document['last_recovery_result'] not in RECOVERY_RESULTS:
            return None, None
        timestamp = datetime.fromisoformat(document['last_recovery_attempt_at'])
        if timestamp.utcoffset() == timedelta(0):
            return timestamp, document['last_recovery_result']
    except (OSError, KeyError, TypeError, ValueError, RecursionError):
        pass
    return None, None


def update_wake_request(want_awake):
    """Make a process-scoped Windows system-sleep request while on AC power."""
    if os.name != 'nt':
        return 'unsupported'
    import ctypes

    class PowerStatus(ctypes.Structure):
        _fields_ = [
            ('ac_line_status', ctypes.c_ubyte), ('battery_flag', ctypes.c_ubyte),
            ('battery_life_percent', ctypes.c_ubyte), ('system_status_flag', ctypes.c_ubyte),
            ('battery_life_time', ctypes.c_uint32), ('battery_full_life_time', ctypes.c_uint32),
        ]

    kernel = ctypes.windll.kernel32
    power = PowerStatus()
    on_ac = bool(kernel.GetSystemPowerStatus(ctypes.byref(power))) and power.ac_line_status == 1
    active = want_awake and on_ac
    continuous = 0x80000000
    system_required = 0x00000001
    request = kernel.SetThreadExecutionState
    request.argtypes = (ctypes.c_uint32,)
    request.restype = ctypes.c_uint32
    if not request(continuous | (system_required if active else 0)):
        return 'failed'
    if active:
        return 'active'
    return 'released' if on_ac else 'ac_unavailable'


class Monitor:
    def __init__(self, status_file, timeout, recovery=None, keep_awake=False):
        self.status_file = status_file
        self.timeout = timeout
        self.recovery = recovery
        self.keep_awake = keep_awake
        self.wake_request = 'disabled'
        self.refusals = 0
        self.last_attempt, self.last_result = previous_attempt(status_file)

    def snapshot(self, probe, checked_at):
        return {
            'schema_version': 1,
            'mode': 'recovery' if self.recovery else 'monitor_only',
            'state': probe.state,
            'listener': probe.listener,
            'reason': probe.reason,
            'wake_request': self.wake_request,
            'checked_at': checked_at.isoformat(),
            'consecutive_refusals': self.refusals,
            'last_recovery_attempt_at': self.last_attempt.isoformat() if self.last_attempt else None,
            'last_recovery_result': self.last_result,
        }

    def tick(self):
        probe = poll_health(self.timeout)
        checked_at = datetime.now(timezone.utc)
        if self.keep_awake:
            self.wake_request = update_wake_request(probe.state == 'healthy' or self.recovery is not None)
        self.refusals = self.refusals + 1 if probe.listener == 'refused' else 0
        if self.recovery_due(checked_at):
            if not self.recovery.files_match():
                self.last_attempt = checked_at
                self.last_result = 'verification_failed'
            elif port_available(self.timeout):
                self.last_attempt = datetime.now(timezone.utc)
                self.last_result = 'requested'
                # Persist cooldown before spawning. If status cannot be written, fail closed.
                write_status(self.status_file, self.snapshot(probe, checked_at))
                # Recheck after the disk operation to keep the race window small.
                if port_available(self.timeout):
                    try:
                        self.recovery.launch()
                    except OSError:
                        self.last_result = 'launch_failed'
                    else:
                        self.last_result = 'launched'
                else:
                    # The port changed since the refusal. Require a new streak.
                    self.last_result = 'port_unavailable'
                    self.refusals = 0
            else:
                self.refusals = 0
        write_status(self.status_file, self.snapshot(probe, checked_at))

    def recovery_due(self, now):
        if self.recovery is None or self.refusals < self.recovery.refused_polls:
            return False
        return self.last_attempt is None or now - self.last_attempt >= timedelta(seconds=self.recovery.cooldown_seconds)


def bounded_seconds(text, minimum, maximum):
    try:
        value = float(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError('expected a number of seconds') from exc
    if not minimum <= value <= maximum:
        raise argparse.ArgumentTypeError(f'expected {minimum} to {maximum} seconds')
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--status-file', type=Path, required=True)
    parser.add_argument('--once', action='store_true', help='poll and write one snapshot')
    parser.add_argument('--interval', type=lambda text: bounded_seconds(text, 10, 3600), default=30.0)
    parser.add_argument('--timeout', type=lambda text: bounded_seconds(text, 0.1, 20), default=4.0)
    parser.add_argument('--recovery-config', type=Path, help='explicitly enable recovery with a pinned local JSON file')
    parser.add_argument('--keep-awake-on-ac', action='store_true', help='request system uptime while plugged in')
    args = parser.parse_args(argv)

    try:
        status = local_absolute_path(str(args.status_file))
        recovery = None
        if args.recovery_config:
            config = local_absolute_path(str(args.recovery_config))
            monitor_files = {status, status.with_name(status.name + '.lock')}
            if config in monitor_files:
                raise ValueError('recovery configuration must be separate from monitor state')
            recovery = Recovery.load(config)
            if monitor_files.intersection(recovery.required_files):
                raise ValueError('monitor state cannot be a fingerprinted launch file')
        status.parent.mkdir(parents=True, exist_ok=True)
    except (OSError, ValueError, RecursionError):
        parser.error('invalid status path or recovery configuration')

    try:
        with single_instance(status):
            monitor = Monitor(status, args.timeout, recovery, args.keep_awake_on_ac)
            while True:
                try:
                    monitor.tick()
                except OSError:
                    if args.once:
                        return 1
                if args.once:
                    return 0
                time.sleep(args.interval)
    except AlreadyRunning:
        return 0
    except KeyboardInterrupt:
        return 0
    except OSError:
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
