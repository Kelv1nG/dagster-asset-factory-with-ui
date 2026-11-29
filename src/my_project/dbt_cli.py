"""Invoke dbt with the application's interpreter, including in portable builds."""

import json
import os
import subprocess
import sys
from pathlib import Path


def run_model(
    project: Path, artifacts: Path, model: str, variables: dict
) -> tuple[dict, dict]:
    """Run one real dbt model and read this invocation's JSON artifacts.

    Output streams to the worker console. Profiles stay with the project; dbt
    target and log files belong to the sandbox's invocation directory.
    """
    project, artifacts = project.resolve(), artifacts.resolve()
    artifacts.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable,
        "-m",
        "my_project.dbt_cli",
        "--no-use-colors",
        "--write-json",
        "run",
        "--project-dir",
        str(project),
        "--profiles-dir",
        str(project),
        "--target-path",
        str(artifacts),
        "--log-path",
        str(artifacts / "logs"),
        "--select",
        model,
        "--vars",
        json.dumps(variables),
    ]
    result = subprocess.run(
        command,
        cwd=project,
        env={**os.environ, "DBT_SEND_ANONYMOUS_USAGE_STATS": "false"},
        stderr=subprocess.STDOUT,
        check=False,
    )
    if result.returncode:
        from dagster_dbt.errors import DagsterDbtCliRuntimeError

        raise DagsterDbtCliRuntimeError(
            description=f"dbt failed with exit code {result.returncode}. See console output and {artifacts / 'logs/dbt.log'}."
        )
    return (
        json.loads((artifacts / "manifest.json").read_text(encoding="utf-8")),
        json.loads((artifacts / "run_results.json").read_text(encoding="utf-8")),
    )


if __name__ == "__main__":
    # dbt.cli imports dbt.cli.main while loading its package. Calling the exported
    # entry point avoids executing main twice through runpy's module mechanism.
    from dbt.cli.main import cli

    cli()
