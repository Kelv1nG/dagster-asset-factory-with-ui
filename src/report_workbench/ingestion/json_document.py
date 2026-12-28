"""Strict JSON decoding shared by snapshot validation and table extraction."""

import json
from decimal import Decimal

MAX_BYTES = 10 * 1024 * 1024


def _unique(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return result


def _invalid_number(_: str):
    raise ValueError("Invalid JSON number")


def parse_json(data: bytes | bytearray) -> object:
    return json.loads(
        data.decode("utf-8-sig"),
        parse_float=Decimal,
        parse_constant=_invalid_number,
        object_pairs_hook=_unique,
    )
