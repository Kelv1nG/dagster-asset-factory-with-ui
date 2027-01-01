"""Data dependencies of one report, independent of files, runs and orchestration."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from heapq import heapify, heappop, heappush
from types import MappingProxyType
from typing import Self

from report_workbench.domain.identifiers import identifier

Edges = Mapping[str, tuple[str, ...]]


def source_asset_id(name: str) -> str:
    """The report-local identity shared by graph edges, snapshots and receipts."""
    return "source:" + identifier(name)


class MissingIntermediates(ValueError):
    """A selection would reuse an old result between two newly built assets."""

    def __init__(self, asset_ids: Iterable[str]):
        self.asset_ids = tuple(sorted(asset_ids))
        super().__init__("Include intermediate assets: " + ", ".join(self.asset_ids))


@dataclass(frozen=True)
class ResolvedSelection:
    asset_ids: tuple[str, ...]
    external_parents: dict[str, tuple[str, ...]]


def _reachable(start: set[str], edges: Edges) -> set[str]:
    found: set[str] = set()
    pending = list(start)
    while pending:
        for node in edges[pending.pop()]:
            if node not in found:
                found.add(node)
                pending.append(node)
    return found


@dataclass(frozen=True)
class ReportGraph:
    """Ordered report-local IDs. Source IDs use the existing source: prefix."""

    asset_ids: tuple[str, ...]
    parents: Edges
    children: Edges

    @classmethod
    def from_config(cls, config: dict) -> Self:
        """Read a saved definition or a run's configuration snapshot in memory."""
        # Source-only journals can omit steps, including saved Outlook searches.
        steps = config.get("steps", {})
        return cls.build(
            steps={name: step.get("depends_on", ()) for name, step in steps.items()},
            sources={
                name: (source.get("attachment") or {}).get("mail")
                for name, source in config.get("sources", {}).items()
            },
            workbook_sources={
                name: step["source"]
                for name, step in steps.items()
                if step.get("type") == "excel_table" and step.get("source")
            },
        )

    @classmethod
    def build(
        cls,
        *,
        steps: Mapping[str, Sequence[str]],
        sources: Mapping[str, str | None],
        workbook_sources: Mapping[str, str],
    ) -> Self:
        """Combine explicit step edges, attachment mail and named workbook sources."""
        parents: dict[str, tuple[str, ...]] = {}
        for name, mail in sources.items():
            parents[source_asset_id(name)] = (f"source:{mail}",) if mail else ()
        for name, dependencies in steps.items():
            inputs = tuple(dependencies)
            if name in workbook_sources:
                inputs += ("source:" + workbook_sources[name],)
            parents[identifier(name)] = inputs

        children: dict[str, list[str]] = {name: [] for name in parents}
        for child, inputs in parents.items():
            for parent in inputs:
                if parent == child:
                    raise ValueError(f"Step {child!r} cannot depend on itself")
                if parent not in parents:
                    if parent.startswith("source:"):
                        raise ValueError(
                            f"Unknown source dependency {parent!r} for {child!r}"
                        )
                    identifier(parent)
                    raise ValueError(
                        f"Unknown dependency {parent!r} for step {child!r}"
                    )
                children[parent].append(child)

        # Keep the same lexical tie-breaker as Run selected, regardless of YAML order.
        degrees = {node: len(inputs) for node, inputs in parents.items()}
        ready = [node for node, degree in degrees.items() if degree == 0]
        heapify(ready)
        ordered = []
        while ready:
            node = heappop(ready)
            ordered.append(node)
            for child in children[node]:
                degrees[child] -= 1
                if not degrees[child]:
                    heappush(ready, child)
        if len(ordered) != len(parents):
            # Follow unresolved parents until we reach the actual cycle.
            node = next(name for name, degree in degrees.items() if degree)
            path: dict[str, int] = {}
            while node not in path:
                path[node] = len(path)
                node = next(parent for parent in parents[node] if degrees[parent])
            cycle = [*list(path)[path[node] :], node]
            raise ValueError(
                "Report dependencies contain a cycle: " + " -> ".join(reversed(cycle))
            )
        return cls(
            tuple(ordered),
            MappingProxyType(parents),
            MappingProxyType(
                {key: tuple(sorted(values)) for key, values in children.items()}
            ),
        )

    def ancestors(self, nodes: set[str]) -> set[str]:
        return _reachable(nodes, self.parents)

    def select(self, asset_ids: Sequence[str]) -> ResolvedSelection:
        """Order exactly the requested nodes and identify inputs outside the run."""
        selected = set(asset_ids)
        if (
            not selected
            or len(selected) != len(asset_ids)
            or not selected <= self.parents.keys()
        ):
            raise ValueError("Choose one or more distinct existing assets")
        missing = (
            self.ancestors(selected) & _reachable(selected, self.children)
        ) - selected
        if missing:
            raise MissingIntermediates(missing)
        ordered = tuple(node for node in self.asset_ids if node in selected)
        return ResolvedSelection(
            ordered,
            {
                node: tuple(sorted(set(self.parents[node]) - selected))
                for node in ordered
            },
        )
