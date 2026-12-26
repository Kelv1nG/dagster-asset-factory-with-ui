"""Compatibility alias for report_workbench.ingestion.http.authentication."""

import sys

from report_workbench.ingestion.http import authentication

sys.modules[__name__] = authentication
