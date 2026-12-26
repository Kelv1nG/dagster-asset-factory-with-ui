"""Stream the same opened workbook whose final filesystem path was verified."""

import hashlib
import os
import stat
from pathlib import Path
from typing import BinaryIO
from urllib.parse import quote

from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from report_workbench.outputs.layout import ATTACHMENT_TYPES, exact_path

DOWNLOAD_TYPES = {
    **ATTACHMENT_TYPES,
    ".json": "application/json",
    ".html": "text/html",
    ".msg": "application/vnd.ms-outlook",
}


def _opened_path(stream: BinaryIO) -> Path:
    if os.name == "nt":
        import ctypes
        import msvcrt
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        get_path = kernel.GetFinalPathNameByHandleW
        get_path.argtypes = (
            wintypes.HANDLE,
            wintypes.LPWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
        )
        get_path.restype = wintypes.DWORD
        handle = msvcrt.get_osfhandle(stream.fileno())
        required = get_path(handle, None, 0, 0)
        if not required:
            raise ctypes.WinError(ctypes.get_last_error())
        buffer = ctypes.create_unicode_buffer(required + 1)
        length = get_path(handle, buffer, len(buffer), 0)
        if not length or length >= len(buffer):
            raise OSError("Cannot verify the opened workbook path")
        value = buffer.value
        if value.startswith("\\\\?\\UNC\\"):
            value = "\\\\" + value[8:]
        elif value.startswith("\\\\?\\"):
            value = value[4:]
        return Path(value)
    return Path(os.readlink(f"/proc/self/fd/{stream.fileno()}"))


def workbook_response(
    path: Path, *, expected_digest: str | None = None
) -> StreamingResponse:
    exact_path(path)
    # Open once, then verify the actual handle. A directory may have changed
    # between the earlier registration checks and this open operation.
    stream = open(path, "rb")  # noqa: SIM115 - streaming response owns this handle
    try:
        if _opened_path(stream) != path or not stat.S_ISREG(
            os.fstat(stream.fileno()).st_mode
        ):
            raise FileNotFoundError("Workbook path changed before the download opened")
        if expected_digest is not None:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected_digest:
                raise FileNotFoundError("File changed since publication")
            stream.seek(0)
        size = os.fstat(stream.fileno()).st_size
    except BaseException:
        stream.close()
        raise

    def chunks():
        try:
            while chunk := stream.read(1024 * 1024):
                yield chunk
        finally:
            stream.close()

    return StreamingResponse(
        chunks(),
        media_type=DOWNLOAD_TYPES.get(
            path.suffix.casefold(), "application/octet-stream"
        ),
        headers={
            "Content-Length": str(size),
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(path.name),
        },
        background=BackgroundTask(stream.close),
    )
