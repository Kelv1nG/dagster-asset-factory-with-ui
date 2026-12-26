"""Compatibility alias for report_workbench.ingestion.tables."""

import sys

from report_workbench.ingestion import tables

sys.modules[__name__] = tables
