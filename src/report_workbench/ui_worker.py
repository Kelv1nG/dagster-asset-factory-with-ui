"""Validate report YAML in a subprocess and support the original run command."""

import json
import sys
import tempfile
from pathlib import Path

import dagster as dg

from report_workbench.dagster_backend.legacy import run_request, write_json
from report_workbench.dagster_backend.loader import load_report

__all__ = ["load_report", "main", "write_json"]


def main() -> None:
    if sys.argv[1] != "validate":
        run_request(Path(sys.argv[2]), Path(sys.argv[3]))
        return

    try:
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "defs.yaml").write_text(sys.stdin.read(), encoding="utf-8")
            loaded = load_report(folder, allow_unavailable=True)
            dg.Definitions.validate_loadable(loaded)
        print(json.dumps({"valid": True}))
    except Exception as error:  # noqa: BLE001 - serialize component loader errors
        chain = []
        while error is not None:
            chain.append(str(error))
            error = error.__cause__
        print(json.dumps({"valid": False, "error": chain[-1]}))
        sys.exit(1)


if __name__ == "__main__":
    main()
