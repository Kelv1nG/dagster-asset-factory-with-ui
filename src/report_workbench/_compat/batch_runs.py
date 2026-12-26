"""Compatibility alias for report_workbench.execution.batches."""

import sys

from report_workbench.execution import batches

sys.modules[__name__] = batches
