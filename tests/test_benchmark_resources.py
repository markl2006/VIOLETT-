"""Check units and the Windows process counter independently of the test OS."""

import ctypes
import sys
import unittest
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

from benchmarks.resources import process_peak_mib


class ProcessMemoryTests(unittest.TestCase):
    def test_native_peak_is_positive_on_supported_hosts(self) -> None:
        if sys.platform in ("win32", "linux", "darwin"):
            self.assertGreater(process_peak_mib() or 0, 0)

    def test_posix_units(self) -> None:
        for platform, rss in (("darwin", 3 * 2**19), ("linux", 1536)):
            query = Mock(return_value=SimpleNamespace(ru_maxrss=rss))
            module = SimpleNamespace(RUSAGE_SELF=0, getrusage=query)
            with patch.object(sys, "platform", platform), patch.dict(sys.modules, resource=module):
                self.assertEqual(process_peak_mib(), 1.5)
                query.assert_called_once_with(0)

    def test_windows_peak_working_set_uses_pointer_sized_bytes(self) -> None:
        size = ctypes.sizeof(ctypes.c_size_t)
        peak = (5 if size == 8 else 1) * 2**30

        def read(handle: int, pointer: Any, length: int) -> bool:
            counters = pointer.contents
            self.assertEqual(handle, 123)
            self.assertEqual(length, 8 + 8 * size)
            self.assertEqual(counters.cb, length)
            self.assertEqual(type(counters).PeakWorkingSetSize.offset, 8)
            counters.PeakWorkingSetSize = peak
            counters.WorkingSetSize = 2**20
            counters.PeakPagefileUsage = 2**28
            return True

        with (
            patch.object(sys, "platform", "win32"),
            patch.dict(sys.modules, resource=None),
            patch.object(ctypes, "WinDLL", create=True) as library,
        ):
            kernel = library.return_value
            kernel.GetCurrentProcess.return_value = 123
            kernel.K32GetProcessMemoryInfo.side_effect = read
            self.assertEqual(process_peak_mib(), peak / 2**20)
            kernel.K32GetProcessMemoryInfo.side_effect = None
            kernel.K32GetProcessMemoryInfo.return_value = False
            self.assertIsNone(process_peak_mib())
            library.side_effect = OSError
            self.assertIsNone(process_peak_mib())

    def test_missing_metrics_are_unmeasured(self) -> None:
        with patch.object(sys, "platform", "linux"), patch.dict(sys.modules, resource=None):
            self.assertIsNone(process_peak_mib())
        with patch.object(sys, "platform", "unsupported"):
            self.assertIsNone(process_peak_mib())
