"""Start a source checkout with optional editable add-ons scoped to this run."""

import json
import os
import subprocess
import sys
from pathlib import Path


def local_addons(checkout: Path) -> tuple[Path | None, list[Path]]:
    config = checkout / "addons.local.json"
    try:
        content = config.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return None, []
    try:
        settings = json.loads(content)
    except json.JSONDecodeError as error:
        raise ValueError(f"{config}: {error}") from error
    if not isinstance(settings, dict):
        raise TypeError(f"{config} must contain a JSON object.")

    def resolve(value: object, field: str) -> Path:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{config}: {field} requires a non-empty path.")
        return (checkout / value).resolve()

    manifest = resolve(settings.get("manifest"), "manifest")
    if not manifest.is_file():
        raise ValueError(f"{config}: manifest file not found at {manifest}")
    packages = settings.get("packages")
    if not isinstance(packages, list):
        raise TypeError(f"{config}: packages must be an array of project paths.")
    paths = [resolve(value, "packages") for value in packages]
    for path in paths:
        if not (path / "pyproject.toml").is_file():
            raise ValueError(f"{config}: missing pyproject.toml in {path}")
    return manifest, paths


def launch(checkout: Path, args: list[str]) -> int:
    env = os.environ.copy()
    command = ["uv", "run"]
    if not env.get("WORKBENCH_ADDONS_CONFIG"):
        manifest, packages = local_addons(checkout)
        if manifest is not None:
            env["WORKBENCH_ADDONS_CONFIG"] = str(manifest)
            for path in packages:
                command.extend(["--with-editable", str(path)])
    command.extend(["python", "-m", "report_workbench", *args])
    return subprocess.run(command, cwd=checkout, env=env, check=False).returncode


if __name__ == "__main__":
    try:
        sys.exit(launch(Path(__file__).resolve().parents[1], sys.argv[1:]))
    except (OSError, TypeError, ValueError) as error:
        sys.exit(f"Could not start Workbench: {error}")
    except KeyboardInterrupt:
        sys.exit(130)
