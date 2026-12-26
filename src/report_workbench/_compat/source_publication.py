"""Compatibility alias for report_workbench.outputs.sources."""

import sys

from report_workbench.outputs import sources

sys.modules[__name__] = sources
