"""Generate three plain worksheet tables at independent positions for the demo."""

from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.worksheet import Worksheet


def _write_block(
    sheet: Worksheet,
    row: int,
    column: int,
    title: str,
    headers: list[str],
    records: list[tuple],
    color: str,
) -> None:
    """Write a titled block without creating native Excel Table metadata.

    Args:
        sheet: Worksheet that contains all three independent data blocks.
        row: One-based header row; the section title is placed just above it.
        column: One-based leftmost column of the block.
        title: Human-readable section label, excluded from extracted data.
        headers: Physical source header labels used for discovery.
        records: Typed data rows in physical column order.
        color: Hexadecimal header fill color for this block.
    """
    sheet.cell(row - 1, column, title).font = Font(bold=True, color=color, size=12)
    border = Border(bottom=Side(style="hair", color="D9E2F3"))
    for offset, header in enumerate(headers):
        cell = sheet.cell(row, column + offset, header)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=color)
        cell.alignment = Alignment(vertical="center")
    sheet.row_dimensions[row].height = 24
    for row_offset, record in enumerate(records, start=1):
        for column_offset, value in enumerate(record):
            cell = sheet.cell(row + row_offset, column + column_offset, value)
            cell.border = border
            if row_offset % 2 == 0:
                cell.fill = PatternFill("solid", fgColor="F2F5FA")
            if isinstance(value, date):
                cell.number_format = "yyyy-mm-dd"
            elif headers[column_offset] in {
                "unit_price",
                "list_price",
                "monthly_target",
            }:
                cell.number_format = "#,##0.00"


def build_source(path: Path) -> None:
    """Write the reproducible sample source workbook.

    Args:
        path: Destination .xlsx file for the three scattered tables.
    """
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "Sales"
    sheet.sheet_view.showGridLines = False
    sheet.merge_cells("B1:H1")
    sheet["B1"] = "Monthly sales source pack"
    sheet["B1"].font = Font(size=18, bold=True, color="203864")
    sheet.merge_cells("B2:H2")
    sheet["B2"] = "Three independent tables — selected by header names"
    sheet["B2"].font = Font(italic=True, color="666666")
    _write_block(
        sheet,
        5,
        2,
        "Sales transactions",
        [
            "transaction_id",
            "transaction_date",
            "region",
            "product",
            "quantity",
            "unit_price",
            "status",
        ],
        [
            ("SALE-001", date(2026, 10, 2), "North", "Widget", 2, 100, "completed"),
            ("SALE-002", date(2026, 10, 3), "South", "Widget", 1, 100, "completed"),
            ("SALE-003", date(2026, 10, 5), "North", "Gadget", 3, 50, "completed"),
            ("SALE-004", date(2026, 10, 8), "East", "Widget", 4, 100, "completed"),
            ("SALE-005", date(2026, 10, 10), "South", "Gadget", 2, 50, "completed"),
            ("SALE-006", date(2026, 10, 12), "West", "Gadget", 5, 50, "completed"),
            ("SALE-007", date(2026, 10, 15), "North", "Widget", 1, 100, "cancelled"),
            ("SALE-008", date(2026, 10, 20), "West", "Widget", 2, 100, "completed"),
            ("SALE-009", date(2026, 11, 2), "North", "Gadget", 2, 50, "completed"),
            ("SALE-010", date(2026, 11, 5), "East", "Widget", 1, 100, "completed"),
        ],
        "305496",
    )
    _write_block(
        sheet,
        3,
        11,
        "Product prices",
        ["sku", "product_name", "list_price"],
        [("WGT", "Widget", 100), ("GDT", "Gadget", 50), ("SVC", "Service", 25)],
        "548235",
    )
    _write_block(
        sheet,
        21,
        3,
        "Regional targets",
        ["sales_region", "monthly_target", "owner"],
        [
            ("East", 450, "Maya"),
            ("North", 400, "Leo"),
            ("South", 250, "Nina"),
            ("West", 500, "Omar"),
        ],
        "BF9000",
    )
    sheet["B18"] = (
        "Blank rows separate blocks; no fixed ranges or table names are needed."
    )
    sheet["B18"].font = Font(italic=True, color="666666")
    for column, width in {
        "A": 3,
        "B": 19,
        "C": 20,
        "D": 19,
        "E": 16,
        "F": 12,
        "G": 15,
        "H": 16,
        "I": 4,
        "J": 4,
        "K": 12,
        "L": 20,
        "M": 15,
    }.items():
        sheet.column_dimensions[column].width = width
    workbook.save(path)
    workbook.close()


if __name__ == "__main__":
    build_source(Path(__file__).with_name("source.xlsx"))
