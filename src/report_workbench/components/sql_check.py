"""Translate report-local SQL rules into independent Dagster asset checks."""

import json
import re
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Literal

import dagster as dg
from pydantic import BaseModel, Field, field_validator

from report_workbench.domain.identifiers import identifier
from report_workbench.domain.periods import PeriodType
from report_workbench.execution.context import ReportWorkspace, partitions_for
from report_workbench.execution.sql_checks import evaluate, validate_sql


class SqlCheck(BaseModel, extra="forbid"):
    sql: str
    compare_with: list[str] = Field(default_factory=list)
    on_failure: Literal["warn", "block"] = "warn"

    @field_validator("sql")
    @classmethod
    def query(cls, sql: str) -> str:
        validate_sql(sql)
        return sql


Checks = dict[str, dict[str, SqlCheck]]


def check_dependencies(
    checks: Checks,
    tables: dict[str, str],
    graph: dict[str, list[str]],
    ordered: tuple[str, ...],
) -> dict[str, set[str]]:
    """Preserve blocking edges when a run reuses intermediate tables."""
    gates: dict[str, set[str]] = {key: set() for key in ordered}
    if not checks:
        return gates
    dependencies = {key: set(values) for key, values in graph.items()}
    blocking: dict[str, set[str]] = {}
    op_names = set(graph)
    for target, rules in checks.items():
        if target not in tables:
            raise ValueError(f"Check target {target!r} needs a declared DuckDB table")
        for name, rule in rules.items():
            identifier(name)
            op_name = f"{target}_{name}"
            if op_name in op_names:
                raise ValueError(
                    f"Check {target}.{name} conflicts with an existing Dagster step"
                )
            op_names.add(op_name)
            inputs = [target, *rule.compare_with]
            if len(set(inputs)) != len(inputs) or not set(inputs) <= tables.keys():
                raise ValueError(
                    f"{target}.{name} requires distinct, declared table inputs"
                )
            gate = f"check:{target}:{name}"
            dependencies[gate] = set(inputs)
            if rule.on_failure == "block":
                blocking.setdefault(target, set()).add(gate)

    for key in ordered:
        for parent in graph.get(key, []):
            gates[key].update(gates[parent])
            if parent in blocking:
                gates[key].add(parent)
                dependencies[key].update(blocking[parent])
    try:
        tuple(TopologicalSorter(dependencies).static_order())
    except CycleError as error:
        raise ValueError(
            f"Blocking checks introduce a cycle: {error.args[1]}"
        ) from error
    return gates


def build_check(
    report: str,
    target: str,
    name: str,
    rule: SqlCheck,
    tables: dict[str, str],
    period_type: PeriodType,
    variants: list[str],
    storage: Path | None,
) -> dg.AssetChecksDefinition:
    blocking = rule.on_failure == "block"

    @dg.asset_check(
        asset=dg.AssetKey([report, target]),
        name=name,
        additional_deps=[dg.AssetKey([report, item]) for item in rule.compare_with],
        blocking=blocking,
        partitions_def=partitions_for(period_type, variants),
    )
    def sql_check(context: dg.AssetCheckExecutionContext) -> dg.AssetCheckResult:
        workspace = ReportWorkspace.from_context(
            context, report, storage, period_type=period_type
        )
        plan = {}
        launch = context.run.tags.get("analyst_launch")
        if workspace.sandbox_path and launch:
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", launch):
                raise ValueError("Invalid launch ID")
            journal = workspace.sandbox_path / "runs" / (launch + ".json")
            plan = json.loads(journal.read_text(encoding="utf-8"))["check_inputs"]
        inputs = {tables[key]: plan.get(key) for key in [target, *rule.compare_with]}
        result = evaluate(
            workspace.database_path,
            inputs,
            rule.sql,
            workspace.period.start,
            workspace.period.end,
        )
        return dg.AssetCheckResult(
            passed=result.count == 0,
            severity=dg.AssetCheckSeverity.ERROR
            if blocking
            else dg.AssetCheckSeverity.WARN,
            metadata={"discrepancies": result.count},
        )

    return sql_check
