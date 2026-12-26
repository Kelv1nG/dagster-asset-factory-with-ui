"""Subprocess boundary for loading and running analyst-owned report bundles."""

import json
import os
import sys
import tempfile
import traceback
from contextlib import chdir
from pathlib import Path

import dagster as dg

from report_workbench.addons import allow_unavailable_addons, load_registry
from report_workbench.domain.periods import ReportPeriod


def load_report(folder: Path, *, allow_unavailable: bool = False) -> dg.Definitions:
    # A separate process keeps Dagster's component loader and working directory
    # independent of the HTTP server and other analyst workspaces.
    load_registry()
    with allow_unavailable_addons(allow_unavailable), chdir(folder):
        return dg.ComponentTree.for_test().build_defs_at_path(folder)


def write_json(path: Path, value: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2), encoding="utf-8")
    temporary.replace(path)


def main() -> None:
    mode = sys.argv[1]
    if mode == "validate":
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
        return

    root, request_path = Path(sys.argv[2]), Path(sys.argv[3])
    request = json.loads(request_path.read_text(encoding="utf-8"))
    request["status"] = "RUNNING"
    write_json(request_path, request)
    scope = "shared" if request.get("report_location") == "shared" else ""
    os.environ["REPORT_WORKSPACE_ROOT"] = str(root / "workspaces" / scope)
    os.environ["REPORT_STORAGE_ROOT"] = str(root / "resources" / scope)
    os.environ["DAGSTER_HOME"] = str(root / "state")
    os.environ["PATH"] = (
        str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", "")
    )
    try:
        loaded = load_report(
            Path(request.get("snapshot_path", root / "reports" / request["report_id"]))
        )
        assets = [a for a in loaded.assets or [] if isinstance(a, dg.AssetsDefinition)]
        with dg.DagsterInstance.from_config(str(root / "state")) as instance:
            result = dg.materialize(
                assets,
                partition_key=ReportPeriod.parse(request["month"]).start.isoformat(),
                instance=instance,
                tags={"analyst_launch": request["id"]},
                raise_on_error=False,
            )
        request["dagster_run_id"] = result.run_id
        request["status"] = "SUCCESS" if result.success else "FAILURE"
    except Exception as error:  # noqa: BLE001 - persist worker failures for the UI
        traceback.print_exc()
        request["status"] = "FAILURE"
        request["error"] = str(error)
    write_json(request_path, request)
    sys.exit(0 if request["status"] == "SUCCESS" else 1)


if __name__ == "__main__":
    main()
