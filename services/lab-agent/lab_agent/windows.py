"""Windows Job Object and process-tree containment, no elevated rights needed."""

import ctypes as ct
import secrets
from ctypes import wintypes as win


class _Basic(ct.Structure):
    _fields_ = [
        ("process_time", ct.c_int64),
        ("job_time", ct.c_int64),
        ("flags", win.DWORD),
        ("min_working_set", ct.c_size_t),
        ("max_working_set", ct.c_size_t),
        ("active_processes", win.DWORD),
        ("affinity", ct.c_size_t),
        ("priority", win.DWORD),
        ("scheduling", win.DWORD),
    ]


class _Extended(ct.Structure):
    _fields_ = [
        ("basic", _Basic),
        ("io", ct.c_uint64 * 6),
        ("process_memory", ct.c_size_t),
        ("job_memory", ct.c_size_t),
        ("peak_process", ct.c_size_t),
        ("peak_job", ct.c_size_t),
    ]


class Job:
    """The supervisor retains the last handle after the worker joins."""

    def __init__(self):
        kernel = ct.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateJobObjectW
        create.argtypes = (ct.c_void_p, win.LPCWSTR)
        create.restype = win.HANDLE
        configure = kernel.SetInformationJobObject
        configure.argtypes = (win.HANDLE, ct.c_int, ct.c_void_p, win.DWORD)
        configure.restype = win.BOOL
        self._close = kernel.CloseHandle
        self._close.argtypes = (win.HANDLE,)
        self._close.restype = win.BOOL
        self.name = "ViolettLab-" + secrets.token_hex(32)
        self.handle = create(None, self.name)
        if not self.handle:
            raise ct.WinError(ct.get_last_error())
        limits = _Extended()
        # KILL_ON_JOB_CLOSE | ACTIVE_PROCESS | JOB_MEMORY
        limits.basic.flags = 0x2000 | 0x8 | 0x200
        limits.basic.active_processes = 32
        limits.job_memory = 4 << 30
        if not configure(self.handle, 9, ct.byref(limits), ct.sizeof(limits)):
            error = ct.WinError(ct.get_last_error())
            self.close()
            raise error

    def close(self) -> None:
        if self.handle:
            self._close(self.handle)
            self.handle = None


def join_job(name: str) -> None:
    """Assign the actual interpreter even when a venv redirector owns the Popen handle."""
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    acquire = kernel.OpenJobObjectW
    acquire.argtypes = (win.DWORD, win.BOOL, win.LPCWSTR)
    acquire.restype = win.HANDLE
    current = kernel.GetCurrentProcess
    current.argtypes = ()
    current.restype = win.HANDLE
    assign = kernel.AssignProcessToJobObject
    assign.argtypes = (win.HANDLE, win.HANDLE)
    assign.restype = win.BOOL
    close = kernel.CloseHandle
    close.argtypes = (win.HANDLE,)
    close.restype = win.BOOL
    handle = acquire(1, False, name)  # JOB_OBJECT_ASSIGN_PROCESS
    if not handle:
        raise ct.WinError(ct.get_last_error())
    try:
        if not assign(handle, current()):
            raise ct.WinError(ct.get_last_error())
    finally:
        close(handle)
