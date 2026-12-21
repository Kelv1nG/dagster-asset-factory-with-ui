"""Generate the small authored template used by the monthly-sales example."""

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.worksheet.worksheet import Worksheet


def _format_sheet(
    sheet: Worksheet, headers: list[str], widths: list[int], color: str
) -> None:
    """Give each example table a clear heading, numeric cells, and frozen headers."""
    sheet.sheet_view.showGridLines = False
    sheet["A1"].font = Font(size=16, bold=True)
    sheet.freeze_panes = "A4"
    for index, (header, width) in enumerate(zip(headers, widths, strict=True), start=1):
        cell = sheet.cell(3, index, header)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=color)
        sheet.column_dimensions[cell.column_letter].width = width
    sheet.row_dimensions[3].height = 24


def build_template(path: Path) -> None:
    """Write three example sheets using named sales, product, and target records."""
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "Monthly Sales"
    sheet["A1"] = "Monthly sales - {{ partition }}"
    _format_sheet(sheet, ["Region", "Sales amount"], [36, 22], "305496")
    sheet["A4"] = "{% for sale in processed.regional_sales %}{{ sale.region }}"
    sheet["B4"] = "{{ sale.sales_amount }}{% endfor %}"
    sheet["B4"].number_format = "#,##0.00"
    sheet["A5"] = "Total sales"
    sheet["A5"].font = Font(bold=True)
    sheet["B5"] = "{{ processed.totals.total_sales }}"
    sheet["B5"].font = Font(bold=True)
    sheet["B5"].number_format = "#,##0.00"

    products = workbook.create_sheet("Product Catalog")
    products["A1"] = "Product catalog - {{ partition }}"
    _format_sheet(
        products, ["Product code", "Product name", "List price"], [18, 28, 18], "548235"
    )
    products["A4"] = "{% for product in processed.product_catalog %}{{ product.sku }}"
    products["B4"] = "{{ product.product_name }}"
    products["C4"] = "{{ product.list_price }}{% endfor %}"
    products["C4"].number_format = "#,##0.00"

    targets = workbook.create_sheet("Regional Targets")
    targets["A1"] = "Regional sales targets - {{ partition }}"
    _format_sheet(
        targets,
        ["Region", "Account owner", "Monthly target", "Actual sales", "Variance"],
        [18, 20, 20, 20, 20],
        "BF9000",
    )
    targets["A4"] = "{% for target in processed.regional_targets %}{{ target.region }}"
    targets["B4"] = "{{ target.owner }}"
    targets["C4"] = "{{ target.target_amount }}"
    targets["D4"] = "{{ target.actual_sales }}"
    targets["E4"] = "{{ target.variance }}{% endfor %}"
    for cell in targets[4][2:]:
        cell.number_format = "#,##0.00;[Red](#,##0.00)"
    targets["A7"] = "Variance = actual sales minus monthly target."
    targets["A7"].font = Font(italic=True, color="666666")
    workbook.save(path)
    workbook.close()


if __name__ == "__main__":
    build_template(Path(__file__).with_name("template.xlsx"))
