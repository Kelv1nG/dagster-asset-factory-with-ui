"""Regenerate the one-table source workbook for the single-row example."""

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.worksheet.table import Table, TableStyleInfo


def build_source(path: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "Metrics"
    sheet.sheet_view.showGridLines = False
    sheet.column_dimensions["A"].width = 2
    sheet.column_dimensions["B"].width = 22
    sheet.column_dimensions["C"].width = 18
    sheet.column_dimensions["D"].width = 18
    sheet["B2"] = "Regional sales source"
    sheet["B3"] = sheet.title
    sheet["B2"].font = Font(name="Helvetica Neue", size=14, bold=True, color="233B50")
    sheet["B3"].font = Font(name="Helvetica Neue", size=10, color="666666")
    rule = Side(style="thin", color="A9C2D2")
    for row in sheet["B2:D2"]:
        for cell in row:
            cell.border = Border(bottom=rule)

    for cell, value in zip(
        sheet[5][1:4], ("region", "actual_sales", "sales_target"), strict=True
    ):
        cell.value = value
        cell.font = Font(name="Helvetica Neue", size=10, bold=True)
        cell.alignment = Alignment(horizontal="center", vertical="center")
    for row_number, values in enumerate(
        (("North", 1250, 1000), ("South", 900, 1000), ("West", 1100, 1050)),
        start=6,
    ):
        for column_number, value in enumerate(values, start=2):
            cell = sheet.cell(row_number, column_number, value)
            cell.font = Font(name="Helvetica Neue", size=10)
            cell.alignment = Alignment(vertical="center")
            if column_number > 2:
                cell.number_format = "#,##0.00;[Red](#,##0.00)"
                cell.alignment = Alignment(horizontal="right", vertical="center")
        sheet.row_dimensions[row_number].height = 14
    sheet.row_dimensions[5].height = 18
    sheet.freeze_panes = "C6"

    table = Table(displayName="RegionMetrics", ref="B5:D8")
    table.tableStyleInfo = TableStyleInfo(
        name="TableStyleMedium2",
        showFirstColumn=False,
        showLastColumn=False,
        showRowStripes=True,
        showColumnStripes=False,
    )
    sheet.add_table(table)
    workbook.calculation.calcMode = "autoNoTable"
    workbook.calculation.iterate = True
    workbook.calculation.iterateCount = 100
    workbook.calculation.iterateDelta = 0.001
    workbook.save(path)
    workbook.close()


if __name__ == "__main__":
    build_source(Path(__file__).with_name("source.xlsx"))
