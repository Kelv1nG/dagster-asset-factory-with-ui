"""A file provider shared by the Dagster and HTTP integration tests."""

from pathlib import PurePosixPath

from report_workbench.addons import source_file_result

NAMED_BOOK = {
    "id": "named_book",
    "label": "Named workbook",
    "kind": "source",
    "output_types": ["xls", "xlsx"],
    "backend": "tests.named_provider:fetch",
    "settings": [
        {"key": "object_ref", "kind": "text", "label": "Object", "required": True}
    ],
}


def fetch(*, settings, staging_path, period, variant):
    from importlib import import_module

    key = settings["object_ref"]
    if key.startswith("failed/"):
        raise ValueError("Failed refresh")
    import_module("period_book").fetch(
        settings={"key": key, "region": "North"},
        period=period,
        variant=variant,
        staging_path=staging_path,
    )
    return source_file_result(PurePosixPath(key).name)
