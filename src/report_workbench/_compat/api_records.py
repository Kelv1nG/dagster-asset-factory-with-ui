"""Compatibility alias for report_workbench.ingestion.json_records."""

import sys

from report_workbench.ingestion import json_records as records

sys.modules[__name__] = records
