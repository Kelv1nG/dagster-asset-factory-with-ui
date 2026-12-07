"""Reject repeated YAML mapping names before configuration entries are discarded."""

from pathlib import Path

import dagster as dg
import yaml
from yaml.nodes import MappingNode, ScalarNode, SequenceNode


def validate_mapping_names(context: dg.ResolutionContext, kind: str = "step") -> None:
    """Check an original named mapping because YAML dictionaries lose duplicates.

    Args:
        context: Resolution context positioned at the report's named mapping.
        kind: Entry label to use in duplicate-name diagnostics.

    In-memory model inputs already have unique mapping keys. File-backed inputs
    retain source coordinates, which identify the exact mapping in the YAML tree.
    """
    tree = context.source_position_tree
    source = tree.lookup(context.path) if tree else None
    if source is None or not Path(source.filename).is_file():
        return

    for document in yaml.compose_all(Path(source.filename).read_text()):
        if document is None or not (
            document.start_mark.line + 1
            <= source.start.line
            <= document.end_mark.line + 1
        ):
            continue
        node = document
        for part in context.path:
            if isinstance(node, MappingNode):
                node = next(
                    (
                        value
                        for key, value in reversed(node.value)
                        if isinstance(key, ScalarNode) and key.value == str(part)
                    ),
                    None,
                )
            elif isinstance(node, SequenceNode) and isinstance(part, int):
                node = node.value[part]
            else:
                return
        if not isinstance(node, MappingNode):
            return
        names: set[str] = set()
        for key, _ in node.value:
            if isinstance(key, ScalarNode):
                if key.value in names:
                    raise ValueError(
                        f"Duplicate {kind} name {key.value!r} at "
                        f"{source.filename}:{key.start_mark.line + 1}"
                    )
                names.add(key.value)
        return
