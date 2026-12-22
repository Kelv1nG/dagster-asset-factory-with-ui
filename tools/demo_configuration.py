"""Create a new, isolated compatibility demo without touching a user's library."""

import argparse
from pathlib import Path
from shutil import copytree, ignore_patterns

import yaml

from report_workbench.workspace import EXAMPLE


def create_demo(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=False)
    reports = root / "reports"
    copytree(
        EXAMPLE,
        reports / "monthly_sales",
        ignore=ignore_patterns("logs", "target", "__pycache__"),
    )
    template = yaml.safe_load((EXAMPLE / "defs.yaml").read_text(encoding="utf-8"))
    for name, version in (
        ("archived_sales", "0.0"),
        ("future_sales", "1.0"),
        ("legacy_sales", None),
        ("invalid_sales", None),
    ):
        folder = reports / name
        folder.mkdir()
        attrs = {**template["attributes"], "report_id": name}
        if version is None:
            attrs.pop("schema_version")
        else:
            attrs["schema_version"] = version
        text = yaml.safe_dump({**template, "attributes": attrs}, sort_keys=False)
        if name == "invalid_sales":
            text = "attributes: [\n"
        (folder / "defs.yaml").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="New sandbox folder")
    args = parser.parse_args()
    try:
        create_demo(args.directory)
    except FileExistsError:
        parser.error("Choose a new folder. The destination already exists.")
    print(
        f'Open the demo with uv run python -m report_workbench.ui --workspace "{args.directory.resolve()}"'
    )
