"""Parse Workbench launch options and report startup failures to the caller."""

import argparse
import os
import traceback
import webbrowser
from pathlib import Path

from report_workbench.runtime.session import SandboxBusy, find_running, read_build


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    # Keep --help independent of the API and Dagster imports.
    from report_workbench.application import run

    try:
        run(args)
    except SandboxBusy as error:
        running = find_running(args.workspace)
        if running is None:
            parser.exit(1, f"{error}. Try reopening after startup finishes.\n")
        print(
            f"This sandbox is already running at {running}. Updates apply after it closes."
        )
        if not args.no_browser:
            webbrowser.open(running)
    except Exception:
        if args.startup_log is not None:
            try:
                args.startup_log.parent.mkdir(parents=True, exist_ok=True)
                args.startup_log.write_text(traceback.format_exc(), encoding="utf-8")
            except OSError:
                pass  # Preserve the original failure if diagnostic storage also fails.
        raise


def build_parser() -> argparse.ArgumentParser:
    packaged = read_build()["packaged"]
    workspace = (
        Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local")))
        / "ReportWorkbench/Sandbox"
        if packaged
        else Path("analyst-sandbox")
    )
    parser = argparse.ArgumentParser(
        prog="python -m report_workbench",
        description="Open an analyst's local report sandbox",
    )
    parser.add_argument("--workspace", type=Path, default=workspace)
    parser.add_argument(
        "--shared-reports", type=Path, help="Set the default shared reports folder"
    )
    parser.add_argument(
        "--deployment",
        type=Path,
        help="Optional initial shared-folder defaults for a new sandbox",
    )
    parser.add_argument("--port", type=int, default=0 if packaged else 8765)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument(
        "--static-root", type=Path, help="Serve a compiled workplace Angular build"
    )
    parser.add_argument(
        "--startup-log",
        type=Path,
        help="Write unexpected startup failures to this local log",
    )
    return parser
