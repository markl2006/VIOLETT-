"""Fixed-purpose child process. Start with isolated Python, never accept code or paths."""

import ctypes
import errno
import json
import os
import socket
import sys
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from time import process_time

if sys.platform == "win32":
    raise ImportError("Native Windows experiment confinement is unavailable")

import resource

# Only trusted, installed program code loads before confinement. No site or cwd imports.
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from violett.prime.experiment_families import family


def _linux() -> None:
    sc = ctypes.CDLL("libseccomp.so.2")
    sc.seccomp_init.restype = ctypes.c_void_p
    ctx = ctypes.c_void_p(sc.seccomp_init(0x50000 | errno.EPERM))
    if not ctx:
        raise RuntimeError
    for name in (
        b"read write close lseek fstat exit exit_group brk mmap munmap mprotect mremap "
        b"madvise futex clock_gettime getrusage rt_sigaction rt_sigreturn rt_sigprocmask "
        b"sigaltstack getpid gettid"
    ).split():
        number = sc.seccomp_syscall_resolve_name(name)
        if number >= 0 and sc.seccomp_rule_add(ctx, 0x7FFF0000, number, 0):
            raise RuntimeError
    if sc.seccomp_load(ctx):
        raise RuntimeError
    sc.seccomp_release(ctx)


def _restrict() -> None:
    for key, limit in (
        (resource.RLIMIT_CPU, 2),
        (resource.RLIMIT_FSIZE, 0),
        (resource.RLIMIT_NPROC, 0),
        (resource.RLIMIT_CORE, 0),
    ):
        resource.setrlimit(key, (limit, limit))
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (256 << 20, 256 << 20))
        _linux()
    elif sys.platform == "darwin":
        lib = ctypes.CDLL("/usr/lib/libsandbox.dylib")
        if lib.sandbox_init(b"(version 1)(deny default)", 0, None):
            raise RuntimeError
    else:
        raise RuntimeError
    # Refuse even the fixed calculation if a deny check unexpectedly succeeds.
    try:
        os.close(os.open(__file__, os.O_RDONLY))
    except PermissionError:
        pass
    else:
        raise RuntimeError
    try:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
    except PermissionError:
        pass
    else:
        raise RuntimeError

    # Check the OS prohibition itself with a child that can only exit immediately.
    try:
        pid = os.fork()
    except OSError as exc:
        if exc.errno not in (errno.EAGAIN, errno.EPERM, errno.EACCES):
            raise
    else:
        if pid == 0:
            os._exit(1)
        os.waitpid(pid, 0)
        raise RuntimeError("Process creation was not denied")


def main() -> None:
    if not (sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode):
        raise RuntimeError
    _restrict()
    raw = sys.stdin.buffer.read(8193)
    if len(raw) > 8192:
        raise ValueError
    request = json.loads(raw)
    lab = family(request.pop("family"))
    version = request.pop("version")
    if type(version) is not int or version != lab.version:
        raise ValueError("Unsupported experiment version")
    op, seed = request["op"], request["seed"]
    if type(seed) is not int or not 0 <= seed < 2**31:
        raise ValueError
    if op != "observe" and request.get("candidate") not in lab.candidates:
        raise PermissionError
    if op == "observe" and set(request) == {"op", "seed"}:
        result: object = asdict(lab.observe(seed))
    elif op == "evaluate" and set(request) == {"op", "seed", "candidate"}:
        result = asdict(lab.evaluate(seed, request["candidate"]))
    elif op == "verify" and set(request) == {"op", "seed", "candidate", "evaluation"}:
        result = lab.verify(seed, request["candidate"], lab.evaluation(**request["evaluation"]))
    else:
        raise ValueError
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    receipt = {
        "result": result,
        "family": lab.name,
        "request_digest": sha256(raw).hexdigest(),
        "cpu_ms": round(process_time() * 1000, 3),
        "peak_kib": peak // 1024 if sys.platform == "darwin" else peak,
        "platform": sys.platform,
    }
    data = json.dumps(receipt, allow_nan=False).encode()
    if len(data) > 8192:
        raise ValueError
    sys.stdout.buffer.write(data)


if __name__ == "__main__":
    main()
