"""Own the sandbox, start its services, then serve the local FastAPI app."""

import argparse
import json
import socket
import webbrowser
from collections.abc import Callable
from pathlib import Path

import uvicorn

from report_workbench.addons import BUNDLED_UI, bundled_addons
from report_workbench.api.app import create_app
from report_workbench.runtime.session import RuntimeSession, sandbox_session
from report_workbench.workspace import Workspace


def run(args: argparse.Namespace) -> None:
    # Acquire exclusive ownership before initialization can recover stale runs.
    with sandbox_session(args.workspace) as session:
        serve_workspace(args, session)


def serve_workspace(args: argparse.Namespace, session: RuntimeSession) -> None:
    workspace = Workspace(session.root, session=session)
    try:
        if args.shared_reports is not None:
            workspace.configure_reports(
                {
                    "shared_reports_path": str(args.shared_reports),
                    "default_location": "shared",
                }
            )
        elif args.deployment is not None:
            apply_deployment_defaults(workspace, args.deployment)
        print("Starting Report Workbench…", flush=True)
        workspace.start_engine()
        _serve_http(workspace, session, args)
    except KeyboardInterrupt:
        print("\nStopping Report Workbench.")
    finally:
        workspace.close()


def apply_deployment_defaults(workspace: Workspace, deployment_path: Path) -> None:
    """An initial shared location never replaces an analyst's saved preferences."""
    if workspace.library.settings_path.exists():
        return
    try:
        deployment = json.loads(deployment_path.read_text(encoding="utf-8"))
        if not isinstance(deployment, dict):
            raise TypeError("Deployment defaults must be a JSON object")
        if deployment.get("shared_reports_path"):
            workspace.configure_reports(
                {
                    "shared_reports_path": deployment["shared_reports_path"],
                    "default_location": "shared",
                }
            )
    except (OSError, ValueError, TypeError) as error:
        workspace.startup_warnings.append(
            f"Could not apply the initial shared folder: {error}"
        )


def packaged_ui_root() -> Path | None:
    bundled = bundled_addons()
    if bundled is None:
        return None
    root = bundled[0].parent / BUNDLED_UI
    if not (root / "index.html").is_file():
        raise ValueError("Packaged workplace UI is missing its entry page")
    return root


class WorkbenchServer(uvicorn.Server):
    """Publish readiness only when Uvicorn has started accepting connections."""

    def __init__(self, config: uvicorn.Config, ready: Callable[[], None]) -> None:
        super().__init__(config)
        self.ready = ready

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets=sockets)
        if self.started:
            self.ready()


def _serve_http(
    workspace: Workspace, session: RuntimeSession, args: argparse.Namespace
) -> None:
    with socket.create_server(("127.0.0.1", args.port)) as listener:
        port = listener.getsockname()[1]
        url = f"http://127.0.0.1:{port}"

        def ready() -> None:
            session.publish(port)
            print(
                f"Report Workbench: {url}\nAPI docs: {url}/docs\nBuild: {workspace.build_id}\nWorkspace: {workspace.root}\nKeep this console open. Ctrl+C stops the application.",
                flush=True,
            )
            if not args.no_browser:
                webbrowser.open(url)

        static_root = getattr(args, "static_root", None) or packaged_ui_root()
        app = create_app(workspace, static_root)
        server = WorkbenchServer(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=port,
                loop="asyncio",
                http="h11",
                ws="none",
                log_level="warning",
                access_log=False,
                timeout_graceful_shutdown=10,
            ),
            ready,
        )
        server.run(sockets=[listener])
        if not server.started:
            raise RuntimeError("The local API server did not finish starting")
