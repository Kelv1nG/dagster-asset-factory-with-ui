"""Compatibility alias for report_workbench.ingestion.http.records."""

import sys

from report_workbench.ingestion.http import records

sys.modules[__name__] = records
