"""Compatibility alias for report_workbench.outputs.delivery."""

import sys

from report_workbench.outputs import delivery

sys.modules[__name__] = delivery
