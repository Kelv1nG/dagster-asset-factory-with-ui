"""Compatibility alias for report_workbench.reports.period_headers."""

import sys

from report_workbench.reports import period_headers

sys.modules[__name__] = period_headers
