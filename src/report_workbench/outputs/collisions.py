"""Directory reservations across reports, periods, variants and previous runs."""

import os
from itertools import combinations
from pathlib import Path

from report_workbench.outputs.layout import exact_path
from report_workbench.outputs.ownership import check_directory, output_identity


def overlaps(first: Path, second: Path) -> bool:
    return first.is_relative_to(second) or second.is_relative_to(first)


class DirectoryReservations:
    """Include inactive reports in comparisons without accessing their output roots."""

    def __init__(self, workspace: Path, registered: list[dict]):
        self.workspace = workspace
        self.known_paths = {Path(item["path"]) for item in registered}
        self.published = {
            (
                Path(os.path.normcase(str(Path(item["path"]).parent))),
                output_identity(
                    item["report_id"],
                    item["location"],
                    item["period"],
                    item["stage"],
                    item.get("variant"),
                ),
            )
            for item in registered
        }
        self.destinations: dict[tuple[Path, tuple[str, ...]], bool] = {}

    def reserve(
        self, path: Path, identity: tuple[str, ...], *, active: bool, declared: set[str]
    ) -> None:
        key = Path(os.path.normcase(str(path)))
        self.destinations[key, identity] = active
        if not active:
            return
        check_directory(
            self.workspace,
            path,
            identity,
            self.known_paths | {exact_path(path / name) for name in declared},
            create_owner=False,
        )
        if any(
            owner != identity and overlaps(key, existing)
            for existing, owner in self.published
        ):
            raise ValueError(
                "Output layout collides with previously published report files"
            )

    def check_collisions(self) -> None:
        for ((first, owner), active), ((second, other), other_active) in combinations(
            self.destinations.items(), 2
        ):
            if (active or other_active) and owner != other and overlaps(first, second):
                raise ValueError(
                    "Output layout causes a collision between report directories"
                )
