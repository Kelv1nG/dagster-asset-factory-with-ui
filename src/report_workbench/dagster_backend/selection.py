"""Translate exact-selection errors into the Workbench rebuild response."""

from report_workbench.dagster_backend.models import UpstreamRebuildRequired
from report_workbench.domain.report_graph import (
    MissingIntermediates,
    ReportGraph,
    ResolvedSelection,
)

__all__ = ["ResolvedSelection", "resolve_selection"]


def resolve_selection(config: dict, asset_ids: tuple[str, ...]) -> ResolvedSelection:
    try:
        return ReportGraph.from_config(config).select(asset_ids)
    except MissingIntermediates as error:
        raise UpstreamRebuildRequired(list(error.asset_ids)) from error
