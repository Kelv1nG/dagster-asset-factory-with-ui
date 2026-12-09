"""Request bodies displayed in the interactive API documentation."""

from typing import Any, Literal

from pydantic import UUID4, BaseModel, Field

Location = Literal["local", "shared"]


class FolderSettings(BaseModel):
    shared_reports_path: str | None = None
    default_location: Location = "local"
    output_root: str | None = None
    output_template: str = "{report}/{period}/{stage}"


class OutputPreview(FolderSettings):
    report_id: str = "monthly_sales"
    month: str = Field(pattern=r"^\d{4}-\d{2}$", default="2026-12")
    location: Location = "local"
    output_filename: str = "report.xlsx"
    report_storage: dict[str, str | None] | None = None
    delivery_folder: str | None = None


class ReportDraft(BaseModel):
    configuration: dict[str, Any]
    layout: dict[str, Any] = Field(default_factory=dict)
    sql: dict[str, str] = Field(default_factory=dict)
    revision: str | None = None


class CreateReportRequest(BaseModel):
    report_id: str = Field(min_length=1, description="ID for the new starter report")
    location: Location = "local"


class CopyReportRequest(BaseModel):
    report_id: str = Field(min_length=1, description="ID for the new report copy")
    copy_from: str = Field(min_length=1, description="Existing report ID")
    copy_from_location: Location = "local"
    location: Location = "local"
    draft: ReportDraft | None = None


class RunRequest(BaseModel):
    report_id: str = Field(min_length=1, examples=["monthly_sales"])
    month: str = Field(pattern=r"^\d{4}-\d{2}$", examples=["2026-10"])
    location: Location = "local"
    revision: str | None = Field(default=None, description="Report revision to run")
    asset_id: str | None = Field(
        default=None,
        min_length=1,
        description="Run one step or source:NAME; omit to run the full report",
    )


class BatchReport(BaseModel):
    report_id: str = Field(min_length=1)
    location: Location = "local"


class BatchRunRequest(BaseModel):
    request_id: UUID4
    month: str = Field(pattern=r"^\d{4}-\d{2}$")
    reports: list[BatchReport] = Field(min_length=1)
