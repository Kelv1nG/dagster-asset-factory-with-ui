"""Compatibility alias for report_workbench.outputs.downloads."""

import sys

from report_workbench.outputs import downloads

sys.modules[__name__] = downloads
