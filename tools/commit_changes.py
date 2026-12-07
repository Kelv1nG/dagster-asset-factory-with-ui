#!/usr/bin/env python3
"""Temporary helper for the newly initialized repository.

Preview: .venv/bin/python tools/commit_changes.py
Commit:  .venv/bin/python tools/commit_changes.py --commit

Run from a terminal with writable Git metadata. This helper leaves the stray
empty front/package-lock.json untracked and removes itself after full success.
It creates local commits only; it does not push or change branches.
"""

import argparse
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

BLOCKS = [
    [
        "feat(reporting): add monthly report pipeline and workbook demo",
        [
            ".gitignore",
            "README.md",
            "docs/DBT.md",
            "docs/DEVELOPMENT.md",
            "docs/INGESTION.md",
            "docs/REPORTS.md",
            "docs/superpowers/plans/2026-11-26-dbt-reporting-progress.md",
            "docs/superpowers/plans/2026-11-26-dbt-reporting.md",
            "docs/superpowers/plans/2026-11-26-monthly-sales-poc.md",
            "docs/superpowers/plans/2026-11-26-monthly-sales-progress.md",
            "docs/superpowers/plans/2026-11-26-polars-inference-progress.md",
            "docs/superpowers/plans/2026-11-26-polars-inference.md",
            "docs/superpowers/plans/2026-11-28-example-tables.md",
            "docs/superpowers/plans/2026-11-28-local-report-storage.md",
            "docs/superpowers/plans/2026-11-28-report-scope-progress.md",
            "docs/superpowers/plans/2026-11-28-report-scope.md",
            "docs/superpowers/plans/2026-11-28-scattered-tables.md",
            "docs/superpowers/specs/2026-11-26-dbt-reporting-design.md",
            "docs/superpowers/specs/2026-11-26-polars-inference-design.md",
            "docs/superpowers/specs/2026-11-28-local-report-storage-design.md",
            "docs/superpowers/specs/2026-11-28-report-scope-design.md",
            "docs/superpowers/specs/2026-11-28-scattered-tables-design.md",
            "pyproject.toml",
            "sandbox/dagster.yaml",
            "src/report_workbench/__init__.py",
            "src/report_workbench/components/__init__.py",
            "src/report_workbench/components/dbt_table.py",
            "src/report_workbench/components/excel_report.py",
            "src/report_workbench/components/excel_table.py",
            "src/report_workbench/components/report.py",
            "src/report_workbench/definitions.py",
            "src/report_workbench/defs/__init__.py",
            "src/report_workbench/defs/monthly_sales/README.md",
            "src/report_workbench/defs/monthly_sales/build_source.py",
            "src/report_workbench/defs/monthly_sales/build_template.py",
            "src/report_workbench/defs/monthly_sales/dbt/dbt_project.yml",
            "src/report_workbench/defs/monthly_sales/dbt/models/summary.sql",
            "src/report_workbench/defs/monthly_sales/dbt/profiles.yml",
            "src/report_workbench/defs/monthly_sales/defs.yaml",
            "src/report_workbench/defs/monthly_sales/source.xlsx",
            "src/report_workbench/defs/monthly_sales/template.xlsx",
            "src/report_workbench/inspection_exports.py",
            "src/report_workbench/report_sources.py",
            "src/report_workbench/report_workspace.py",
            "src/report_workbench/report_yaml.py",
            "src/report_workbench/sql_queries.py",
            "src/report_workbench/table_frames.py",
            "tests/__init__.py",
            "tests/report_helpers.py",
            "tests/test_dbt_table.py",
            "tests/test_excel_report.py",
            "tests/test_excel_table.py",
            "tests/test_header_selection.py",
            "tests/test_monthly_sales.py",
            "tests/test_report_bundle.py",
            "tests/test_report_component.py",
            "tests/test_report_sources.py",
            "tests/test_report_workspace.py",
            "tests/test_table_frames.py",
            "uv.lock",
        ],
    ],
    [
        "feat(workbench): add Svelte UI and shared analyst report libraries",
        [
            ".gitattributes",
            "README.md",
            "docs/UI.md",
            "docs/superpowers/plans/2026-11-28-resizable-panels.md",
            "docs/superpowers/plans/2026-11-28-svelte-migration.md",
            "docs/superpowers/plans/2026-11-28-ui-prototype-progress.md",
            "docs/superpowers/plans/2026-11-29-shared-report-folders.md",
            "frontend/index.html",
            "frontend/package-lock.json",
            "frontend/package.json",
            "frontend/src/App.svelte",
            "frontend/src/app.css",
            "frontend/src/components/AssetsView.svelte",
            "frontend/src/components/Icon.svelte",
            "frontend/src/components/NameDialog.svelte",
            "frontend/src/components/NodeSettings.svelte",
            "frontend/src/components/ReportFolders.svelte",
            "frontend/src/components/ResizeHandle.svelte",
            "frontend/src/components/RunActivity.svelte",
            "frontend/src/components/RunHistory.svelte",
            "frontend/src/components/SettingField.svelte",
            "frontend/src/components/Sidebar.svelte",
            "frontend/src/components/StatusBadge.svelte",
            "frontend/src/components/WorkflowCanvas.svelte",
            "frontend/src/components/WorkspacePanels.svelte",
            "frontend/src/lib/api.js",
            "frontend/src/lib/graph.mjs",
            "frontend/src/lib/panels.js",
            "frontend/src/lib/settings.js",
            "frontend/src/lib/theme.js",
            "frontend/src/lib/workbench.svelte.js",
            "frontend/src/main.js",
            "frontend/svelte.config.js",
            "frontend/tests/app.test.mjs",
            "frontend/tests/graph.test.mjs",
            "frontend/tests/panels.test.mjs",
            "frontend/tests/theme.test.mjs",
            "frontend/vite.config.js",
            "launch-ui.bat",
            "src/report_workbench/report_library.py",
            "src/report_workbench/ui.py",
            "src/report_workbench/ui_static/.vite/manifest.json",
            "src/report_workbench/ui_static/assets/index-UAwFOf3s.js",
            "src/report_workbench/ui_static/assets/index-t9KzUaeB.css",
            "src/report_workbench/ui_static/index.html",
            "src/report_workbench/ui_worker.py",
            "tests/test_report_library.py",
            "tests/test_ui.py",
        ],
    ],
    [
        "feat(calendar): add extensible business-day calendar",
        [
            "docs/DATES.md",
            "docs/REPORTS.md",
            "src/report_workbench/business_calendar.py",
            "tests/test_business_calendar.py",
        ],
    ],
    [
        "docs(packaging): plan portable Windows releases and updates",
        [
            "docs/superpowers/plans/2026-11-29-windows-packaging.md",
            "docs/superpowers/specs/2026-11-29-windows-packaging-design.md",
        ],
    ],
]


def git(*args, capture=False, content=None, check=True):
    return subprocess.run(
        ["git", "-C", str(ROOT), *args],
        input=content,
        text=True,
        capture_output=capture,
        check=check,
    )


def stage_text(path, content):
    oid = git(
        "hash-object", "-w", "--stdin", content=content, capture=True
    ).stdout.strip()
    git("update-index", "--add", "--cacheinfo", f"100644,{oid},{path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", action="store_true")
    options = parser.parse_args()
    for message, files in BLOCKS:
        print(f"{message} ({len(files)} files)", flush=True)
    if not options.commit:
        print("Preview only. Add --commit to create these four local commits.")
        return
    git("rev-parse", "--is-inside-work-tree", capture=True)
    if git("rev-parse", "--verify", "HEAD", capture=True, check=False).returncode == 0:
        raise SystemExit(
            "Expected the newly initialized repository with no commits. Stop and review existing history."
        )
    if git("diff", "--cached", "--name-only", capture=True).stdout.strip():
        raise SystemExit(
            "Existing staged changes found; review them before running this helper."
        )
    for key in ("user.name", "user.email"):
        if not git("config", "--get", key, capture=True, check=False).stdout.strip():
            raise SystemExit(f"Configure Git {key} before creating commits.")
    for index, (message, files) in enumerate(BLOCKS):
        for name in files:
            if not (ROOT / name).is_file():
                raise SystemExit(f"Expected file is missing: {name}")
        git("add", "--", *files)
        if index == 0:
            readme = (ROOT / "README.md").read_text()
            start = readme.index("## Local analyst UI prototype\n")
            end = readme.index("One report folder contains", start)
            stage_text("README.md", readme[:start] + readme[end:])
            contract = (ROOT / "docs/REPORTS.md").read_text()
            start = contract.index("For Python utilities that derive")
            end = contract.index("`sources` maps", start)
            stage_text("docs/REPORTS.md", contract[:start] + contract[end:])
        git("diff", "--cached", "--check")
        git("diff", "--cached", "--stat")
        git("commit", "-m", message)
    git("log", "-4", "--oneline")
    Path(__file__).unlink()
    git("status", "--short")


if __name__ == "__main__":
    main()
