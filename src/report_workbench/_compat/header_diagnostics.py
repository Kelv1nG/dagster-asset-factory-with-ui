"""Compatibility alias for report_workbench.ingestion.excel.diagnostics."""

import sys

from report_workbench.ingestion.excel import diagnostics

sys.modules[__name__] = diagnostics
