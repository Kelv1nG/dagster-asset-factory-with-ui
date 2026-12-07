"""A small real code location used only by native service acceptance tests."""

import os
from pathlib import Path

import dagster as dg

from report_workbench.dbt_cli import run_model

ROOT = Path(__file__).parent
VERSION = (ROOT / "version.txt").read_text(encoding="utf-8")
PARTITIONS = dg.StaticPartitionsDefinition(["2026-10-01"])


def trace(name):
    with (ROOT / "trace.txt").open("a", encoding="utf-8") as stream:
        stream.write(f"{name}:{VERSION}\n")


@dg.asset(partitions_def=PARTITIONS)
def upstream():
    trace("upstream")


@dg.asset(deps=[upstream], partitions_def=PARTITIONS)
def downstream():
    trace("downstream")


@dg.asset(partitions_def=PARTITIONS)
def slow_dbt(context: dg.AssetExecutionContext):
    run_model(
        ROOT / "dbt",
        ROOT / "artifacts" / context.run_id,
        "slow",
        {"duckdb_path": str(ROOT / "working.duckdb")},
    )


defs = dg.Definitions(
    assets=[upstream, downstream, slow_dbt],
    jobs=[
        dg.define_asset_job(
            "workbench_report",
            executor_def=dg.in_process_executor,
            tags={"fixture/version": VERSION, "fixture/code_pid": str(os.getpid())},
        )
    ],
)
