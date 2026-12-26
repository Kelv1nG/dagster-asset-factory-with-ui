"""Compatibility alias for report_workbench.reports.library."""

import sys

from report_workbench.reports import library

sys.modules[__name__] = library
