"""Read and serialize report YAML, retaining duplicate-key diagnostics."""

from pathlib import Path
from typing import TYPE_CHECKING

import yaml
from yaml.constructor import ConstructorError
from yaml.nodes import MappingNode, ScalarNode, SequenceNode

if TYPE_CHECKING:
    import dagster as dg


class _DefinitionLoader(yaml.SafeLoader):
    """PyYAML otherwise silently chooses the last of two schema declarations."""

    def construct_mapping(self, node, deep=False):
        if isinstance(node, yaml.MappingNode):
            self.flatten_mapping(node)
        seen = set()
        for key, _ in node.value:
            if isinstance(key, yaml.ScalarNode):
                if key.value in seen:
                    raise ConstructorError(None, None, "Duplicate key", key.start_mark)
                seen.add(key.value)
        return super().construct_mapping(node, deep=deep)


def load_definition(path: Path) -> dict:
    """Read a single document without silently accepting duplicate names."""
    try:
        return yaml.load(path.read_text(encoding="utf-8"), Loader=_DefinitionLoader)
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        detail = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
        cause = (
            "Duplicate YAML key"
            if getattr(error, "problem", None) == "Duplicate key"
            else "Invalid YAML"
        )
        message = f"{cause}{detail}. Correct the definition and refresh."
        raise ValueError(message) from error
    except (LookupError, AttributeError, OverflowError, ValueError, TypeError) as error:
        # Explicit scalar tags can fail inside PyYAML's native constructors.
        raise ValueError(
            "Invalid YAML value. Review the definition and refresh."
        ) from error


def dump_definition(component: str, attributes: dict) -> str:
    return yaml.safe_dump(
        {"type": component, "attributes": attributes}, sort_keys=False
    )


def validate_mapping_names(context: "dg.ResolutionContext", kind: str = "step") -> None:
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
