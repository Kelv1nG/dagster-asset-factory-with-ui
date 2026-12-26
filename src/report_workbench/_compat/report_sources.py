"""Compatibility alias for report_workbench.ingestion.sources."""

import sys

from report_workbench.ingestion import sources

sys.modules[__name__] = sources
