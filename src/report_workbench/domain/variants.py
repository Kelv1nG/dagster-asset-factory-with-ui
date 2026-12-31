"""Validate the optional, report-defined variant dimension."""

import re
from collections.abc import Sequence

from report_workbench.domain.filenames import validate_segment


def validate_variant(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", value
    ):
        raise ValueError(
            "Variant keys must start with a letter or digit and use up to 64 letters, digits, underscores or hyphens"
        )
    validate_segment(value)
    return value


def validate_variants(values: Sequence[object]) -> tuple[str, ...]:
    variants = tuple(validate_variant(value) for value in values)
    if len({value.casefold() for value in variants}) != len(variants):
        raise ValueError("Variant keys must be unique ignoring case")
    return variants


def validate_run_variant(variants: Sequence[str], variant: str | None) -> None:
    if variants and variant not in variants:
        raise ValueError("Choose a configured variant for this report")
    if not variants and variant is not None:
        raise ValueError("This report has no variants")


def variant_segment(variant: str) -> str:
    return variant if variant == "_shared" else validate_variant(variant)
