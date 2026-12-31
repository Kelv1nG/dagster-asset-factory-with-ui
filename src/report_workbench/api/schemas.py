"""Request bodies displayed in the interactive API documentation."""

from typing import Any, Literal

from pydantic import UUID4, BaseModel, Field, StrictStr, model_validator

from report_workbench.domain.periods import PERIOD_PATTERN, PeriodType

Location = Literal["local", "shared"]


class FolderSettings(BaseModel):
    shared_reports_path: str | None = None
    default_location: Location = "local"
    output_root: str | None = None
    output_template: str = "{report}/{period}/{stage}"


class OutputPreview(FolderSettings):
    report_id: str = "monthly_sales"
    month: str = Field(
        pattern=PERIOD_PATTERN, default="2026-12", description="Report period key"
    )
    location: Location = "local"
    output_filename: str = "report.xlsx"
    report_storage: dict[str, str | None] | None = None
    delivery_folder: str | None = None
    variant: StrictStr | None = None


class JsonPreviewRequest(BaseModel, extra="forbid"):
    report_id: str
    location: Location = "local"
    month: str = Field(pattern=PERIOD_PATTERN)
    variant: StrictStr | None = None
    settings: dict[str, Any]
    source: dict[str, Any]


class EmailTablesRequest(BaseModel):
    report_id: str
    source: str
    month: str = Field(pattern=PERIOD_PATTERN)
    location: Location = "local"
    variant: StrictStr | None = None
    header_row: int | None = Field(default=None, ge=1, strict=True)
    header_row_end: int | None = Field(default=None, ge=1, strict=True)

    @model_validator(mode="after")
    def check_range(self):
        from report_workbench.components.email_table import validate_header_range

        validate_header_range(self.header_row, self.header_row_end)
        return self


class ReportDraft(BaseModel):
    configuration: dict[str, Any]
    layout: dict[str, Any] = Field(default_factory=dict)
    sql: dict[str, str] = Field(default_factory=dict)
    revision: str | None = None


class CreateReportRequest(BaseModel):
    report_id: str = Field(min_length=1, description="ID for the new starter report")
    location: Location = "local"
    period_type: PeriodType = "monthly"


class CopyReportRequest(BaseModel):
    report_id: str = Field(min_length=1, description="ID for the new report copy")
    copy_from: str = Field(min_length=1, description="Existing report ID")
    copy_from_location: Location = "local"
    location: Location = "local"
    draft: ReportDraft | None = None


class CheckDependenciesRequest(BaseModel, extra="forbid"):
    tables: dict[str, str]
    checks: dict[str, str]


class CheckPreviewRequest(BaseModel, extra="forbid"):
    report_id: StrictStr
    location: Location = "local"
    revision: StrictStr
    month: StrictStr = Field(pattern=PERIOD_PATTERN)
    variant: StrictStr | None = None
    asset_id: StrictStr
    check_name: StrictStr


class RunRequest(BaseModel, extra="forbid"):
    refresh_shared: bool = False
    check_name: StrictStr | None = Field(
        default=None, min_length=1, description="Evaluate only this check on asset_id"
    )
    refresh_mail: bool = False
    report_id: str = Field(min_length=1, examples=["monthly_sales"])
    month: str = Field(
        pattern=PERIOD_PATTERN, examples=["2026-10"], description="Report period key"
    )
    location: Location = "local"
    revision: str | None = Field(default=None, description="Report revision to run")
    variant: StrictStr | None = None
    asset_id: str | None = Field(
        default=None,
        min_length=1,
        description="Run one step or source:NAME; omit to run the full report",
    )


class SelectionRequest(BaseModel, extra="forbid"):
    report_id: StrictStr = Field(min_length=1)
    month: StrictStr = Field(pattern=PERIOD_PATTERN)
    location: Location = "local"
    variant: StrictStr | None = None
    revision: StrictStr = Field(min_length=1)
    mode: Literal["selected"]
    asset_ids: list[StrictStr] = Field(min_length=1)


class BatchReport(BaseModel):
    refresh_shared: bool = False
    report_id: str = Field(min_length=1)
    location: Location = "local"
    variants: list[StrictStr | None] | None = Field(
        default=None,
        min_length=1,
        description="Omit for all configured variants. Send [null] to select an exact period-only run.",
    )


class BatchRunRequest(BaseModel):
    request_id: UUID4
    month: str = Field(pattern=PERIOD_PATTERN, description="Shared report period key")
    reports: list[BatchReport] = Field(min_length=1)
