"""Compatibility alias for report_workbench.outputs.inspection."""

import sys

from report_workbench.outputs import inspection

sys.modules[__name__] = inspection
