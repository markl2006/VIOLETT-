"""Process-wide memory high-water mark for the offline benchmarks."""

import sys


def process_peak_mib() -> float | None:
    """Return peak resident memory in MiB, or None when unavailable on this host."""
    try:
        if sys.platform == "win32":
            import ctypes

            class ProcessMemoryCounters(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_uint32),
                    ("PageFaultCount", ctypes.c_uint32),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            kernel = ctypes.WinDLL("kernel32")
            current = kernel.GetCurrentProcess
            current.argtypes = ()
            current.restype = ctypes.c_void_p
            query = kernel.K32GetProcessMemoryInfo
            query.argtypes = (
                ctypes.c_void_p,
                ctypes.POINTER(ProcessMemoryCounters),
                ctypes.c_uint32,
            )
            query.restype = ctypes.c_int
            counters = ProcessMemoryCounters()
            counters.cb = ctypes.sizeof(counters)
            if not query(current(), ctypes.pointer(counters), counters.cb):
                return None
            peak = int(counters.PeakWorkingSetSize) / 2**20
        elif sys.platform in ("linux", "darwin"):
            import resource

            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            peak = rss / (2**20 if sys.platform == "darwin" else 1024)
        else:
            return None
    except (ImportError, AttributeError, OSError):
        return None
    return peak if peak > 0 else None
