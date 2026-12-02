"""Normal Windows shutdown waits for descendants, not just the root host."""

import ctypes
import os
import unittest
from unittest.mock import Mock, patch

from report_workbench.dagster_backend.windows_job import WindowsJob, _Accounting


@unittest.skipUnless(os.name == "nt", "Windows kernel job ownership")
class WindowsJobShutdownTest(unittest.TestCase):
    def test_close_waits_until_all_job_processes_have_exited(self):
        job = WindowsJob.__new__(WindowsJob)
        job.handle = 123
        job.kernel = Mock()
        events = []
        remaining = iter([1, 0])

        def query(_handle, kind, pointer, _size, _result):
            if kind == 3:
                values = ctypes.cast(pointer, ctypes.POINTER(ctypes.c_size_t))
                values[0] = (1 << 32) | 1
                values[1] = 99
                return True
            active = next(remaining)
            ctypes.cast(pointer, ctypes.POINTER(_Accounting)).contents.active = active
            events.append(active)
            return True

        job.kernel.QueryInformationJobObject.side_effect = query
        job.kernel.TerminateJobObject.return_value = True
        job.kernel.OpenProcess.return_value = 456
        job.kernel.WaitForSingleObject.side_effect = lambda *_args: (
            events.append("waited") or 0
        )
        job.kernel.CloseHandle.side_effect = lambda _handle: events.append("closed")
        with patch("time.sleep"):
            job.close()
        self.assertEqual(events, [1, 0, "waited", "closed", "closed"])
        job.kernel.TerminateJobObject.assert_called_once_with(123, 1)
