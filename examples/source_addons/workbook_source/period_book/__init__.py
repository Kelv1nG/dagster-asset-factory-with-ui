"""Generate a two-column workbook for Excel Import."""

from openpyxl import Workbook


def fetch(*, settings, period, variant, staging_path):
    workbook = Workbook()
    try:
        sheet = workbook.active
        sheet.title = "Sales"
        sheet.append(["region", "period"])
        sheet.append([settings["region"], period.key])
        workbook.save(staging_path)
    finally:
        workbook.close()
