"""Compatibility alias for report_workbench.domain.variants."""

import sys

from report_workbench.domain import variants

sys.modules[__name__] = variants
