"""Resolve restricted runtime expressions in report settings."""

import ast
import re
from calendar import monthrange
from datetime import date

import dagster as dg
from excel_template_writer.date_formats import format_date, parse_date_format

from report_workbench.domain.business_calendar import BusinessCalendar
from report_workbench.domain.periods import ReportPeriod
from report_workbench.outputs.layout import validate_workbook_filename
from report_workbench.reports.run_values import RunValues, run_values

_PLACEHOLDER = re.compile(r"\{\{(.*?)\}\}", re.DOTALL)
_RUNTIME_START = re.compile(r"\{\{\s*(?:\(?\s*reporting_period\b|run\s*\.)", re.DOTALL)
_RUN_EXPRESSION = re.compile(
    r"run\s*\.\s*(?P<group>variant|period|quarter|previous_quarter)"
    r"(?:\s*\.\s*(?P<field>[a-z_]+))?"
    r"(?:\s*\|\s*date\s*\(\s*"
    r"""(?P<format>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')\s*\))?"""
)
_EXPRESSION = re.compile(
    r"(?:reporting_period|\(\s*reporting_period\s*"
    r"(?P<sign>[+-])\s*(?P<months>[0-9]+)M\s*\))"
    r"\s*\.\s*(?P<rule>business_start|calendar_start|business_end|calendar_end)\s*:\s*(?P<format>.*?)\s*",
    re.DOTALL,
)
_SEPARATORS = re.compile(r"[/ ._\-]*")
_TOKEN = re.compile(r"YYYY|YY|MM|DD")


def _run_text(expression: re.Match[str], values: RunValues) -> str:
    """Only traverse the run mapping. Accept one literal date pattern."""
    group, field = expression["group"], expression["field"]
    value = values.get(group)
    if group == "variant" and value is None:
        raise ValueError("run.variant requires a selected variant")
    if group == "previous_quarter" and value is None:
        raise ValueError("previous quarter is outside years 1-9999")
    if isinstance(value, dict) and field in value:
        scalar = value[field]
    elif isinstance(value, str) and field is None:
        scalar = value
    else:
        raise ValueError("unsupported placeholder")
    if expression["format"] is None:
        return str(scalar)
    if not isinstance(scalar, date):
        raise TypeError("date filter requires a date field")
    # Match the writer's quoted string escaping without evaluating expressions.
    try:
        pattern = ast.literal_eval(expression["format"])
        return format_date(scalar, parse_date_format(pattern))
    except (SyntaxError, ValueError) as error:
        raise ValueError(f"invalid date format: {error}") from error


def resolve_header_reference_template(
    context: dg.ResolutionContext, value: str | None
) -> str | None:
    """Resolve a scoped header reference while preserving runtime placeholders."""
    if value is None:
        return None
    return _resolve_header_text(context, value)


def resolve_path_template(
    context: dg.ResolutionContext, value: str | None
) -> str | None:
    """Preserve reporting-period expressions until a workbook month is selected."""
    return resolve_header_reference_template(context, value)


def _resolve_header_text(context: dg.ResolutionContext, value: str) -> str:
    protected = _PLACEHOLDER.sub(
        lambda match: (
            "{% raw %}" + match[0] + "{% endraw %}"
            if _RUNTIME_START.match(match[0])
            else match[0]
        ),
        value,
    )
    return context.resolve_value(protected, as_type=str)


def resolve_header_templates(
    context: dg.ResolutionContext, value: list[str] | str | None
) -> list[str] | str | None:
    """Keep runtime placeholders literal during Dagster's scoped Jinja pass.

    Other scoped expressions retain their existing behavior, including an
    expression providing the entire header list. No report month exists yet.
    """
    if isinstance(value, list):
        return [
            _resolve_header_text(context.at_path(index), header)
            for index, header in enumerate(value)
        ]
    if value is None:
        return None
    return context.resolve_value(value, as_type=list[str])


def resolve_period_header(
    header: str,
    reporting_period: date | ReportPeriod,
    calendar: BusinessCalendar | None = None,
    *,
    variant: str | None = None,
) -> str:
    """Inject formatted dates relative to the selected report period.

    Accept run fields and legacy reporting_period expressions with month offsets.
    """
    return _resolve_period_text(header, reporting_period, calendar, "header", variant)


def resolve_period_path(
    path: str,
    reporting_period: date | ReportPeriod,
    calendar: BusinessCalendar | None = None,
    *,
    variant: str | None = None,
) -> str:
    """Apply the same restricted date language to an original workbook path."""
    return _resolve_period_text(
        path, reporting_period, calendar, "workbook path", variant
    )


def resolve_raw_period_path(
    path: str, reporting_period: date | ReportPeriod, *, variant: str | None = None
) -> str:
    """Resolve path dates in stored YAML before Dagster resolves scoped values."""
    return _resolve_raw_period_text(path, reporting_period, "workbook path", variant)


def resolve_report_filename(
    filename: str, reporting_period: date | ReportPeriod, *, variant: str | None = None
) -> str:
    """Resolve the report date before validating the final workbook basename."""
    resolved = _resolve_raw_period_text(
        filename, reporting_period, "output filename", variant
    )
    return validate_workbook_filename(resolved)


def _resolve_raw_period_text(
    value: str, reporting_period: date | ReportPeriod, label: str, variant: str | None
) -> str:

    def resolve(match: re.Match[str]) -> str:
        token = match[0]
        return (
            _resolve_period_text(token, reporting_period, None, label, variant)
            if _RUNTIME_START.match(token)
            else token
        )

    resolved = _PLACEHOLDER.sub(resolve, value)
    malformed_period = _RUNTIME_START.search(resolved)
    if malformed_period:
        _resolve_period_text(
            resolved[malformed_period.start() :], reporting_period, None, label, variant
        )
    return resolved


def _resolve_period_text(
    value: str,
    reporting_period: date | ReportPeriod,
    calendar: BusinessCalendar | None,
    label: str,
    variant: str | None,
) -> str:
    calendar = calendar if calendar is not None else BusinessCalendar()
    closing_day = (
        reporting_period.last_day
        if isinstance(reporting_period, ReportPeriod)
        else date(
            reporting_period.year,
            reporting_period.month,
            monthrange(reporting_period.year, reporting_period.month)[1],
        )
    )

    def fail(reason: str) -> ValueError:
        return ValueError(f"Invalid {label} {value!r}: {reason}")

    def literal(text: str) -> str:
        if "{{" in text or "}}" in text:
            raise fail("unbalanced placeholder delimiters")
        return text

    parts: list[str] = []
    values = None
    position = 0
    for placeholder in _PLACEHOLDER.finditer(value):
        parts.append(literal(value[position : placeholder.start()]))
        token = placeholder[1].strip()
        if run_expression := _RUN_EXPRESSION.fullmatch(token):
            if values is None:
                values = run_values(reporting_period, variant, calendar)
            try:
                parts.append(_run_text(run_expression, values))
            except (TypeError, ValueError) as error:
                raise fail(f"{error} in {placeholder[0]!r}") from error
            position = placeholder.end()
            continue
        expression = _EXPRESSION.fullmatch(token)
        if expression is None:
            raise fail(f"unsupported placeholder {placeholder[0]!r}")
        pattern = expression["format"]
        if not _SEPARATORS.fullmatch(_TOKEN.sub("", pattern)) or not _TOKEN.search(
            pattern
        ):
            raise fail(f"invalid date format {pattern!r} in {placeholder[0]!r}")
        digits = (expression["months"] or "0").lstrip("0") or "0"
        # Bound before int conversion, including pathological configured offsets.
        if len(digits) > 6:
            raise fail(f"month offset is outside years 1–9999 in {placeholder[0]!r}")
        offset = int(digits) * (-1 if expression["sign"] == "-" else 1)
        month_index = (closing_day.year - 1) * 12 + closing_day.month - 1 + offset
        if not 0 <= month_index < 9999 * 12:
            raise fail(f"month offset is outside years 1–9999 in {placeholder[0]!r}")
        year, month = month_index // 12 + 1, month_index % 12 + 1
        rule = expression["rule"]
        if rule.endswith("_start"):
            day = (
                reporting_period.start
                if not offset and isinstance(reporting_period, ReportPeriod)
                else date(year, month, 1)
            )
            if rule == "business_start":
                day = calendar.on_or_after(day)
        else:
            day = (
                date(year, month, monthrange(year, month)[1]) if offset else closing_day
            )
            if rule == "business_end":
                day = calendar.on_or_before(day)
        tokens = {
            "YYYY": f"{day.year:04d}",
            "YY": f"{day.year % 100:02d}",
            "MM": f"{day.month:02d}",
            "DD": f"{day.day:02d}",
        }
        parts.append(_TOKEN.sub(lambda match, tokens=tokens: tokens[match[0]], pattern))
        position = placeholder.end()
    parts.append(literal(value[position:]))
    return "".join(parts)
