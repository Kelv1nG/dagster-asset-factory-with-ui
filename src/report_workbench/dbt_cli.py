"""Invoke dbt with the application's interpreter, including in portable builds."""

import json
import os
import subprocess
import sys
from pathlib import Path


def _invoke(
    project: Path,
    artifacts: Path,
    action: str,
    variables: dict,
    model: str | None = None,
) -> None:
    """Run a dbt CLI action with isolated artifacts and interrupt handling."""
    project, artifacts = project.resolve(), artifacts.resolve()
    artifacts.mkdir(parents=True, exist_ok=True)
    from report_workbench.execution.shared_tables import attachment

    shared = attachment.get()
    if shared is None:
        return _execute(project, artifacts, action, variables, model, project)

    from tempfile import TemporaryDirectory

    import yaml

    # Keep profile contents out of retained dbt artifacts.
    with TemporaryDirectory(dir=artifacts) as directory:
        profiles = Path(directory)
        profile = yaml.safe_load((project / "profiles.yml").read_text(encoding="utf-8"))
        for group in profile.values():
            if not isinstance(group, dict):
                continue
            for output in group.get("outputs", {}).values():
                if output.get("type") == "duckdb":
                    output.setdefault("attach", []).append(
                        {"path": str(shared), "alias": "wb_shared", "read_only": True}
                    )
        (profiles / "profiles.yml").write_text(
            yaml.safe_dump(profile), encoding="utf-8"
        )
        _execute(project, artifacts, action, variables, model, profiles)


def _execute(
    project: Path,
    artifacts: Path,
    action: str,
    variables: dict,
    model: str | None,
    profiles: Path,
) -> None:
    command = [
        sys.executable,
        "-m",
        "report_workbench.dbt_cli",
        "--no-use-colors",
        "--write-json",
        action,
        "--project-dir",
        str(project),
        "--profiles-dir",
        str(profiles),
        "--target-path",
        str(artifacts),
        "--log-path",
        str(artifacts / "logs"),
    ]
    if model is not None:
        command.extend(["--select", model])
    command.extend(["--vars", json.dumps(variables)])
    process = subprocess.Popen(
        command,
        cwd=project,
        env={**os.environ, "DBT_SEND_ANONYMOUS_USAGE_STATS": "false"},
        stderr=subprocess.STDOUT,
    )
    try:
        while True:
            try:
                returncode = process.wait(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                # Windows' infinite subprocess wait postpones Python's signal
                # handling. Bounded waits let Dagster interrupt the asset.
                continue
    except BaseException:
        if process.poll() is None:
            if os.name == "nt":
                try:
                    subprocess.run(
                        ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                        check=False,
                        capture_output=True,
                        timeout=10,
                    )
                except (OSError, subprocess.TimeoutExpired):
                    # Keep the original Dagster interruption and still reap the
                    # child if Windows' optional tree helper is unavailable.
                    process.kill()
            else:
                process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        raise
    if returncode:
        from dagster_dbt.errors import DagsterDbtCliRuntimeError

        raise DagsterDbtCliRuntimeError(
            description=f"dbt failed with exit code {returncode}. See console output and {artifacts / 'logs/dbt.log'}."
        )


def parse_project(project: Path, artifacts: Path, variables: dict) -> dict:
    """Resolve dbt model relations without materializing any database objects."""
    _invoke(project, artifacts, "parse", variables)
    return json.loads((artifacts / "manifest.json").read_text(encoding="utf-8"))


def run_model(
    project: Path, artifacts: Path, model: str, variables: dict
) -> tuple[dict, dict]:
    """Run one real dbt model and read this invocation's JSON artifacts.

    Output streams to the worker console. Profiles stay with the project; dbt
    target and log files belong to the sandbox's invocation directory.
    """
    _invoke(project, artifacts, "run", variables, model)
    return (
        json.loads((artifacts / "manifest.json").read_text(encoding="utf-8")),
        json.loads((artifacts / "run_results.json").read_text(encoding="utf-8")),
    )


if __name__ == "__main__":
    # dbt.cli imports dbt.cli.main while loading its package. Calling the exported
    # entry point avoids executing main twice through runpy's module mechanism.
    from dbt.cli.main import cli

    cli()
