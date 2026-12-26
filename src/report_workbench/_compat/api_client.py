"""Compatibility alias for report_workbench.ingestion.http.client."""

import sys

from report_workbench.ingestion.http import client

sys.modules[__name__] = client
