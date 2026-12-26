"""An actual app owner that exits abruptly while its native dbt asset runs."""

import json
import os
import sys
import time
from pathlib import Path

from report_workbench.runtime.filesystem import atomic_text
from tests.report_helpers import SeededWorkspace as Workspace


def main():
    root = Path(sys.argv[1])
    app = Workspace(root)
    initial = app.launch("monthly_sales", "2026-10")
    result = app.wait_for_run(initial["id"])
    if result["status"] != "SUCCESS":
        raise RuntimeError(result["console"])
    report = app.report("monthly_sales")
    (root / "original.sql").write_text(report["sql"]["summary"], encoding="utf-8")
    report["sql"]["summary"] = (
        "select sum(sin(i)) as total from range(10000000000) as t(i)"
    )
    app.save("monthly_sales", report)
    launch = app.launch("monthly_sales", "2026-10", asset_id="summary")
    atomic_text(
        root / "owner-ready.json",
        json.dumps({"launch_id": launch["id"], "owner_pid": os.getpid()}),
    )
    while not (root / "exit-owner").exists():
        time.sleep(0.05)
    os._exit(7)


if __name__ == "__main__":
    main()
