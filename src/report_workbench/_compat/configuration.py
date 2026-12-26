"""Compatibility alias for report_workbench.reports.configuration."""

import sys

from report_workbench.reports import configuration

sys.modules[__name__] = configuration
