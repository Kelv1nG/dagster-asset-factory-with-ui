"""Resolve a restricted reporting-period date language in Excel header text."""

import re
from calendar import monthrange
from datetime import date

import dagster as dg

from report_workbench.business_calendar import BusinessCalendar

_PLACEHOLDER = re.compile(r"\{\{(.*?)\}\}", re.DOTALL)
_RUNTIME_PLACEHOLDER = re.compile(r"\{\{\s*\(?\s*reporting_period\b.*?\}\}", re.DOTALL)
_EXPRESSION = re.compile(
    r"(?:reporting_period|\(\s*reporting_period\s*"
    r"(?P<sign>[+-])\s*(?P<months>[0-9]+)M\s*\))"
    r"\s*\.\s*(?P<rule>business_end|calendar_end)\s*:\s*(?P<format>.*?)\s*",
    re.DOTALL,
)
_SEPARATORS = re.compile(r"[/ ._\-]*")
_TOKEN = re.compile(r"YYYY|YY|MM|DD")


def resolve_header_reference_template(
    context: dg.ResolutionContext, value: str | None
) -> str | None:
    """Resolve a scoped header reference while preserving runtime placeholders."""
    if value is None:
        return None
    return _resolve_header_text(context, value)


def _resolve_header_text(context: dg.ResolutionContext, value: str) -> str:
    protected = _RUNTIME_PLACEHOLDER.sub(
        lambda match: "{% raw %}" + match[0] + "{% endraw %}", value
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
    reporting_period: date,
    calendar: BusinessCalendar | None = None,
) -> str:
    """Inject formatted month-end dates relative to the selected report period.

    The grammar only permits reporting_period, an optional signed month offset,
    an end-date rule, and date-format tokens. It never evaluates expression code.
    """
    calendar = calendar if calendar is not None else BusinessCalendar()

    def fail(reason: str) -> ValueError:
        return ValueError(f"Invalid header {header!r}: {reason}")

    def literal(text: str) -> str:
        if "{{" in text or "}}" in text:
            raise fail("unbalanced placeholder delimiters")
        return text

    parts: list[str] = []
    position = 0
    for placeholder in _PLACEHOLDER.finditer(header):
        parts.append(literal(header[position : placeholder.start()]))
        expression = _EXPRESSION.fullmatch(placeholder[1].strip())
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
        month_index = (
            (reporting_period.year - 1) * 12 + reporting_period.month - 1 + offset
        )
        if not 0 <= month_index < 9999 * 12:
            raise fail(f"month offset is outside years 1–9999 in {placeholder[0]!r}")
        year, month = month_index // 12 + 1, month_index % 12 + 1
        end = date(year, month, monthrange(year, month)[1])
        if expression["rule"] == "business_end":
            end = calendar.on_or_before(end)
        tokens = {
            "YYYY": f"{end.year:04d}",
            "YY": f"{end.year % 100:02d}",
            "MM": f"{end.month:02d}",
            "DD": f"{end.day:02d}",
        }
        parts.append(_TOKEN.sub(lambda match, tokens=tokens: tokens[match[0]], pattern))
        position = placeholder.end()
    parts.append(literal(header[position:]))
    return "".join(parts)
