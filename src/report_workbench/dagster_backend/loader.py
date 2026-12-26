"""Load a report bundle for validation or for the active Dagster code location."""

from contextlib import chdir
from pathlib import Path

import dagster as dg

from report_workbench.addons import allow_unavailable_addons, load_registry


def load_report(folder: Path, *, allow_unavailable: bool = False) -> dg.Definitions:
    # A separate process keeps Dagster's component loader and working directory
    # independent of the HTTP server and other analyst workspaces.
    load_registry()
    with allow_unavailable_addons(allow_unavailable), chdir(folder):
        return dg.ComponentTree.for_test().build_defs_at_path(folder)
