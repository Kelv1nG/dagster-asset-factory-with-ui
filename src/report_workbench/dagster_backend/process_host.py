"""Wait for ownership before starting a background service; no Dagster imports."""

import json
import os
import subprocess
import sys


def main():
    payload = sys.stdin.buffer.readline()
    if not payload:
        return  # The owner died before granting permission to spawn descendants.
    request = json.loads(payload)
    if os.name == "nt":
        from report_workbench.dagster_backend.windows_job import join_job

        join_job(request["job"])
    process = subprocess.Popen(request["command"], stdin=subprocess.DEVNULL)
    try:
        sys.exit(process.wait())
    except KeyboardInterrupt:
        process.terminate()
        process.wait(timeout=10)


if __name__ == "__main__":
    main()
