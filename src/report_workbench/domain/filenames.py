"""Validate Windows path segments without accessing the filesystem."""

import re

RESERVED_DEVICES = re.compile(
    r"^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", re.IGNORECASE
)


def validate_segment(value: str, *, template: bool = False) -> None:
    if (
        not value
        or value in {".", ".."}
        or value[-1] in " ."
        or re.search(r'[<>:"/\\|?*\x00-\x1f]', value)
        or (template and ("{" in value or "}" in value))
        or RESERVED_DEVICES.match(value)
        or len(value) > 255
    ):
        raise ValueError(f"Invalid Windows output folder or filename: {value!r}")
