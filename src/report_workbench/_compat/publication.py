"""Compatibility alias for report_workbench.outputs.transactions."""

import sys

from report_workbench.outputs import transactions

sys.modules[__name__] = transactions
