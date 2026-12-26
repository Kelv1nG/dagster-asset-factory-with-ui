"""Compatibility alias for report_workbench.runtime.windows_dfs."""

import sys

from report_workbench.runtime import windows_dfs

sys.modules[__name__] = windows_dfs
