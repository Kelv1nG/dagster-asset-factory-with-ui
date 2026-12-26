"""Settings for the example workplace source providers."""

from pathlib import Path

EXAMPLES = Path(__file__).resolve().parents[2] / "examples/source_addons"
REPORT = "single_row_report"
JSON_SOURCE = {
    "addon": {
        "id": "period_json",
        "settings": {"payload": "[42]"},
    }
}
BOOK_SOURCE = {
    "addon": {
        "id": "period_book",
        "settings": {"region": "South"},
    }
}
