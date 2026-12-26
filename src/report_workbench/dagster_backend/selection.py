"""Resolve exact Workbench asset selections against the saved report graph."""

from dataclasses import dataclass
from heapq import heapify, heappop, heappush

from report_workbench.dagster_backend.history import asset_parents
from report_workbench.dagster_backend.models import UpstreamRebuildRequired


@dataclass(frozen=True)
class ResolvedSelection:
    asset_ids: tuple[str, ...]
    external_parents: dict[str, tuple[str, ...]]


def resolve_selection(config: dict, asset_ids: tuple[str, ...]) -> ResolvedSelection:
    selected = set(asset_ids)
    names = set(config["steps"]) | {
        "source:" + key for key in config.get("sources", {})
    }
    if not selected or len(selected) != len(asset_ids) or not selected <= names:
        raise ValueError("Choose one or more distinct existing assets")

    parents = {node: set(asset_parents(config, node)) for node in names}
    children: dict[str, set[str]] = {node: set() for node in names}
    for child, inputs in parents.items():
        for parent in inputs:
            if parent not in names:
                raise ValueError(f"Unknown dependency {parent} for {child}")
            children[parent].add(child)

    # An omitted step between two chosen nodes would read a pre-run version.
    def reachable(edges: dict[str, set[str]]) -> set[str]:
        seen = selected.copy()
        pending = list(selected)
        while pending:
            for node in edges[pending.pop()] - seen:
                pending.append(node)
                seen.add(node)
        return seen

    missing = (reachable(parents) & reachable(children)) - selected
    if missing:
        raise UpstreamRebuildRequired(sorted(missing))

    degrees = {node: len(inputs) for node, inputs in parents.items()}
    ready = [node for node in names if not degrees[node]]
    heapify(ready)
    ordered = []
    while ready:
        node = heappop(ready)
        if node in selected:
            ordered.append(node)
        for child in children[node]:
            degrees[child] -= 1
            if not degrees[child]:
                heappush(ready, child)
    if any(degrees.values()):
        raise ValueError("Cycle in report dependencies")
    return ResolvedSelection(
        tuple(ordered),
        {node: tuple(sorted(parents[node] - selected)) for node in ordered},
    )
