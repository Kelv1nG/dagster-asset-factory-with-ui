"""Service trees stop when closed and, on Windows, when their owner crashes."""

import json
import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import IO, Self

from report_workbench.runtime.session import read_build


class OwnedProcessTree:
    def __init__(self, process: subprocess.Popen, job=None):
        self.process = process
        self.job = job
        self.closed = False

    @property
    def pid(self) -> int:
        return self.process.pid

    def poll(self) -> int | None:
        return self.process.poll()

    @classmethod
    def start(
        cls, command: list[str], *, cwd: Path, env: dict[str, str], stdout: IO
    ) -> Self:
        job = None
        if os.name == "nt":
            from report_workbench.dagster_backend.windows_job import WindowsJob

            job = WindowsJob()
        flags = ["-I", "-B", "-X", "utf8"] if read_build()["packaged"] else []
        try:
            process = subprocess.Popen(
                [
                    sys.executable,
                    *flags,
                    "-m",
                    "report_workbench.dagster_backend.process_host",
                ],
                cwd=cwd,
                env=env,
                stdin=subprocess.PIPE,
                stdout=stdout,
                stderr=subprocess.STDOUT,
                creationflags=(
                    subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
                )
                if os.name == "nt"
                else 0,
                start_new_session=os.name != "nt",
            )
        except BaseException:
            if job:
                job.close()
            raise
        tree = cls(process, job)
        try:
            if job:
                job.assign(process.pid)
            assert process.stdin is not None
            process.stdin.write(
                json.dumps(
                    {"command": command, "job": job.name if job else None}
                ).encode()
                + b"\n"
            )
            process.stdin.close()
            return tree
        except BaseException:
            tree.close()
            raise

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        if self.job:
            self.job.close()
        elif os.name != "nt":
            try:
                os.killpg(self.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            if os.name != "nt":
                os.killpg(self.pid, signal.SIGKILL)
            else:
                self.process.kill()
            self.process.wait(timeout=5)
