"""Compatibility alias for report_workbench.reports.publication."""

import sys

from report_workbench.reports import publication

sys.modules[__name__] = publication
