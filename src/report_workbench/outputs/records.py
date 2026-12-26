"""Record the exact source file after staging, independent of its logical name."""

from pathlib import Path
from typing import Self

from pydantic import BaseModel, Field, model_validator

from report_workbench.outputs.inspection import atomic_output
from report_workbench.outputs.layout import exact_path, validate_source_filename
from report_workbench.outputs.transactions import checksum


class FileRecord(BaseModel, frozen=True, extra="forbid"):
    artifact_type: str = Field(pattern=r"^[a-z0-9]+$")
    filename: str
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def validate_name(self) -> Self:
        validate_source_filename(self.filename)
        if Path(self.filename).suffix.lower() != f".{self.artifact_type}":
            raise ValueError("Recorded source filename disagrees with its type")
        return self

    def verify(self, path: Path) -> None:
        if path.name != self.filename or checksum(exact_path(path)) != self.sha256:
            raise ValueError(f"Published source file changed: {path}")


def read_file_record(path: Path) -> FileRecord:
    return FileRecord.model_validate_json(exact_path(path).read_bytes())


def write_file_record(path: Path, record: FileRecord) -> None:
    with atomic_output(exact_path(path)) as temporary:
        temporary.write_text(record.model_dump_json(), encoding="utf-8")
