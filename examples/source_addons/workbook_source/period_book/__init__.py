"""Generate a two-column workbook for Excel Import."""

from pathlib import Path

from openpyxl import Workbook


def fetch(*, settings, period, variant, staging_path):
    # Simulate a remote object using the same rows in either workbook format.
    actual = Path(settings["key"]).suffix[1:].lower()
    rows = (("region", "period"), (settings["region"], period.key))
    if actual == "xls":
        import xlwt

        legacy = xlwt.Workbook()
        sales = legacy.add_sheet("Sales")
        for row, values in enumerate(rows):
            for column, value in enumerate(values):
                sales.write(row, column, value)
        legacy.save(str(staging_path))
        return actual
    workbook = Workbook()
    try:
        sheet = workbook.active
        sheet.title = "Sales"
        for row in rows:
            sheet.append(row)
        workbook.save(staging_path)
    finally:
        workbook.close()
    return actual
