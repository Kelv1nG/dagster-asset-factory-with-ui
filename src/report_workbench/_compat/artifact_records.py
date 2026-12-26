"""Compatibility alias for report_workbench.outputs.records."""

import sys

from report_workbench.outputs import records

sys.modules[__name__] = records
