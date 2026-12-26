"""Compatibility alias for report_workbench.outputs.settings."""

import sys

from report_workbench.outputs import settings

sys.modules[__name__] = settings
