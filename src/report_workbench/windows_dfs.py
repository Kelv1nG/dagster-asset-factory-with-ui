"""Read folder referrals already known to the Windows DFS client."""

import ctypes
from ctypes import wintypes
from pathlib import Path


class _StorageInfo(ctypes.Structure):
    _fields_ = [
        ("state", wintypes.ULONG),
        ("server", wintypes.LPWSTR),
        ("share", wintypes.LPWSTR),
    ]


class _DfsInfo3(ctypes.Structure):
    _fields_ = [
        ("entry_path", wintypes.LPWSTR),
        ("comment", wintypes.LPWSTR),
        ("state", wintypes.DWORD),
        ("target_count", wintypes.DWORD),
        ("targets", ctypes.POINTER(_StorageInfo)),
    ]


def cached_dfs_targets(namespace: Path) -> tuple[Path, ...]:
    """Look up the exact namespace prefix in the client cache without querying a server."""
    netapi = ctypes.WinDLL("netapi32")
    get_info = netapi.NetDfsGetClientInfo
    get_info.argtypes = (
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
    )
    get_info.restype = wintypes.DWORD
    free_buffer = netapi.NetApiBufferFree
    free_buffer.argtypes = (ctypes.c_void_p,)
    free_buffer.restype = wintypes.DWORD

    buffer = ctypes.c_void_p()
    result = get_info(str(namespace).rstrip("\\"), None, None, 3, ctypes.byref(buffer))
    if not buffer:
        return ()
    try:
        if result:
            return ()
        info = ctypes.cast(buffer, ctypes.POINTER(_DfsInfo3)).contents
        if (
            not info.entry_path
            or Path("\\\\" + info.entry_path.lstrip("\\")) != namespace
        ):
            return ()
        targets = []
        for index in range(info.target_count):
            target = info.targets[index]
            if not target.state & 0x2 or not target.server or not target.share:
                continue  # DFS_STORAGE_STATE_ONLINE
            path = Path(
                "\\\\" + target.server.lstrip("\\") + "\\" + target.share.lstrip("\\")
            )
            if (
                path.is_absolute()
                and path.drive.startswith("\\\\")
                and not (
                    path.drive.startswith(("\\\\?\\", "\\\\.\\")) or ".." in path.parts
                )
            ):
                targets.append(path)
        return tuple(targets)
    finally:
        free_buffer(buffer)
