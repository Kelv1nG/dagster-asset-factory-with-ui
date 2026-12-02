"""Windows kernel lifetime ownership; imported only on Windows."""

import ctypes
import time
from ctypes import wintypes
from uuid import uuid4


class _BasicLimits(ctypes.Structure):
    _fields_ = [
        ("process_time", ctypes.c_int64),
        ("job_time", ctypes.c_int64),
        ("flags", wintypes.DWORD),
        ("min_working_set", ctypes.c_size_t),
        ("max_working_set", ctypes.c_size_t),
        ("active_processes", wintypes.DWORD),
        ("affinity", ctypes.c_size_t),
        ("priority", wintypes.DWORD),
        ("scheduling", wintypes.DWORD),
    ]


class _IoCounters(ctypes.Structure):
    _fields_ = [
        (name, ctypes.c_uint64)
        for name in (
            "read_ops",
            "write_ops",
            "other_ops",
            "read_bytes",
            "write_bytes",
            "other_bytes",
        )
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("basic", _BasicLimits),
        ("io", _IoCounters),
        ("process_memory", ctypes.c_size_t),
        ("job_memory", ctypes.c_size_t),
        ("peak_process_memory", ctypes.c_size_t),
        ("peak_job_memory", ctypes.c_size_t),
    ]


class _Accounting(ctypes.Structure):
    _fields_ = [
        (name, ctypes.c_int64)
        for name in ("user", "kernel", "period_user", "period_kernel")
    ] + [(name, wintypes.DWORD) for name in ("faults", "total", "active", "terminated")]


def _kernel():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    signatures = {
        "CreateJobObjectW": ([ctypes.c_void_p, wintypes.LPCWSTR], wintypes.HANDLE),
        "OpenJobObjectW": (
            [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR],
            wintypes.HANDLE,
        ),
        "SetInformationJobObject": (
            [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD],
            wintypes.BOOL,
        ),
        "AssignProcessToJobObject": ([wintypes.HANDLE, wintypes.HANDLE], wintypes.BOOL),
        "IsProcessInJob": (
            [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)],
            wintypes.BOOL,
        ),
        "OpenProcess": (
            [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD],
            wintypes.HANDLE,
        ),
        "GetCurrentProcess": ([], wintypes.HANDLE),
        "TerminateJobObject": ([wintypes.HANDLE, wintypes.UINT], wintypes.BOOL),
        "WaitForSingleObject": ([wintypes.HANDLE, wintypes.DWORD], wintypes.DWORD),
        "CloseHandle": ([wintypes.HANDLE], wintypes.BOOL),
        "QueryInformationJobObject": (
            [
                wintypes.HANDLE,
                ctypes.c_int,
                ctypes.c_void_p,
                wintypes.DWORD,
                ctypes.c_void_p,
            ],
            wintypes.BOOL,
        ),
    }
    for name, (arguments, result) in signatures.items():
        function = getattr(kernel, name)
        function.argtypes = arguments
        function.restype = result
    return kernel


class WindowsJob:
    def __init__(self):
        self.kernel = _kernel()
        self.name = "Local\\ReportWorkbench-" + uuid4().hex
        self.handle = self.kernel.CreateJobObjectW(None, self.name)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = _ExtendedLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.kernel.SetInformationJobObject(
            self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)
        ):
            error = ctypes.WinError(ctypes.get_last_error())
            self.close()
            raise error

    def assign(self, pid: int):
        process = self.kernel.OpenProcess(0x0100 | 0x0001, False, pid)
        if not process:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not self.kernel.AssignProcessToJobObject(self.handle, process):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            self.kernel.CloseHandle(process)

    def close(self):
        if self.handle:
            processes = []
            try:
                # Retain handles before termination so pending process I/O is
                # finished as well as the job's active-process accounting.
                capacity = 32
                while True:
                    buffer = ctypes.create_string_buffer(
                        8 + capacity * ctypes.sizeof(ctypes.c_size_t)
                    )
                    if self.kernel.QueryInformationJobObject(
                        self.handle, 3, buffer, ctypes.sizeof(buffer), None
                    ):
                        count = ctypes.cast(buffer, ctypes.POINTER(wintypes.DWORD))[1]
                        pids = (ctypes.c_size_t * count).from_buffer(buffer, 8)
                        for pid in pids:
                            process = self.kernel.OpenProcess(0x00100000, False, pid)
                            if process:
                                processes.append(process)
                            elif ctypes.get_last_error() != 87:
                                raise ctypes.WinError(ctypes.get_last_error())
                        break
                    if ctypes.get_last_error() != 234:
                        raise ctypes.WinError(ctypes.get_last_error())
                    capacity *= 2
                if not self.kernel.TerminateJobObject(self.handle, 1):
                    raise ctypes.WinError(ctypes.get_last_error())
                deadline = time.monotonic() + 5
                while True:
                    accounting = _Accounting()
                    if not self.kernel.QueryInformationJobObject(
                        self.handle,
                        1,
                        ctypes.byref(accounting),
                        ctypes.sizeof(accounting),
                        None,
                    ):
                        raise ctypes.WinError(ctypes.get_last_error())
                    if accounting.active == 0:
                        break
                    if time.monotonic() >= deadline:
                        raise TimeoutError(
                            "The owned report processes did not finish stopping"
                        )
                    time.sleep(0.01)
                for process in processes:
                    remaining = max(0, int((deadline - time.monotonic()) * 1000))
                    if self.kernel.WaitForSingleObject(process, remaining) != 0:
                        raise TimeoutError(
                            "An owned report process is still releasing its resources"
                        )
            finally:
                # Crash cleanup still uses KILL_ON_JOB_CLOSE. Normal shutdown
                # waits too, so descendant log handles have actually closed.
                for process in processes:
                    self.kernel.CloseHandle(process)
                self.kernel.CloseHandle(self.handle)
                self.handle = None


def job_is_empty(name: str) -> bool:
    kernel = _kernel()
    handle = kernel.OpenJobObjectW(0x0004, False, name)
    if not handle:
        return ctypes.get_last_error() == 2
    try:
        accounting = _Accounting()
        if not kernel.QueryInformationJobObject(
            handle, 1, ctypes.byref(accounting), ctypes.sizeof(accounting), None
        ):
            return False
        return accounting.active == 0
    finally:
        kernel.CloseHandle(handle)


def join_job(name: str):
    """The actual interpreter joins before spawning, including venv redirectors."""
    kernel = _kernel()
    handle = kernel.OpenJobObjectW(0x0001 | 0x0004, False, name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        current = kernel.GetCurrentProcess()
        inside = wintypes.BOOL()
        if not kernel.IsProcessInJob(current, handle, ctypes.byref(inside)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not inside.value and not kernel.AssignProcessToJobObject(handle, current):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        # Only the parent retains a handle. Its crash must kill the whole job.
        kernel.CloseHandle(handle)
