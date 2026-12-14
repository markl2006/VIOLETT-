"""External lifetime and resource limits for curated retrieval bytecode only."""

import ctypes
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager

from .baseline import WORKER_FILES, source_file, digest


def _windows_job(process):
    from ctypes import wintypes as w
    size = ctypes.c_size_t
    class Basic(ctypes.Structure):
        _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64), ("flags", w.DWORD),
                    ("min_ws", size), ("max_ws", size), ("processes", w.DWORD), ("affinity", size),
                    ("priority", w.DWORD), ("scheduling", w.DWORD)]
    class Limits(ctypes.Structure):
        _fields_ = [("basic", Basic), ("io", ctypes.c_uint64 * 6), ("process_memory", size),
                    ("job_memory", size), ("peak_process", size), ("peak_job", size)]
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
    kernel.CreateJobObjectW.restype = w.HANDLE
    kernel.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    handle = kernel.CreateJobObjectW(None, None)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    limits = Limits()
    limits.basic.flags = 0x2000 | 0x100 | 0x08 | 0x02  # kill on close, memory, active processes, CPU time
    limits.basic.process_time = 30 * 10_000_000
    limits.basic.processes = 1
    limits.process_memory = 256 << 20
    if not (kernel.SetInformationJobObject(handle, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            and kernel.AssignProcessToJobObject(handle, int(process._handle))):
        error = ctypes.get_last_error()
        kernel.CloseHandle(handle)
        raise ctypes.WinError(error)
    return lambda: kernel.CloseHandle(handle)


def worker_factory(workspaces, cancelled=lambda: False, *, timeout=60, expected_hashes=None):
    workspaces = Path(workspaces)
    @contextmanager
    def session(program, notes):
        init = json.dumps({"program": program, "notes": notes}, ensure_ascii=False).encode() + b"\n"
        if len(init) > 600000 or cancelled():
            raise RuntimeError("Trial cancelled or input exceeds allowance")
        workspaces.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="trial-", dir=workspaces) as tmp:
            folder = Path(tmp).resolve()
            for name in WORKER_FILES:
                data = source_file(Path(__file__).parent, name)
                if expected_hashes is not None and expected_hashes.get(name) != digest(data):
                    raise ValueError("Worker source differs from its pinned baseline")
                (folder / name).write_bytes(data)
            env = {k:os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
            proc = subprocess.Popen([sys.executable, "-I", "-S", "-B", "-X", "utf8", str(folder / "worker_entry.py")],
                                    cwd=folder, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, close_fds=True,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            release = None
            deadline = time.monotonic() + timeout
            output = queue.Queue()
            def read():
                while True:
                    row = proc.stdout.readline(32770)
                    output.put(row)
                    if not row or len(row) > 32769:
                        return
            def response():
                while time.monotonic() < deadline and not cancelled():
                    try:
                        row = output.get(timeout=0.035)
                    except queue.Empty:
                        continue
                    if not row or len(row) > 32769:
                        raise RuntimeError("Restricted worker failed or exceeded output limit")
                    return json.loads(row)
                raise TimeoutError("Restricted trial cancelled or expired")
            reader = None
            try:
                release = _windows_job(proc) if os.name == "nt" else None
                reader = threading.Thread(target=read, daemon=True)
                reader.start()
                proc.stdin.write(init)
                proc.stdin.flush()
                if response() != {"ready": True}:
                    raise RuntimeError("Restricted worker did not pass preflight")
                def predict(query):
                    if cancelled() or time.monotonic() >= deadline:
                        raise TimeoutError("Trial cancelled")
                    proc.stdin.write(json.dumps(query).encode() + b"\n")
                    proc.stdin.flush()
                    return response()
                yield predict
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=3)
                if release:
                    release()
                if reader:
                    reader.join(timeout=1)
                proc.stdin.close()
                proc.stdout.close()
    return session
