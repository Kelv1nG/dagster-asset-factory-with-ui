"""Compatibility alias for report_workbench.ingestion.frames."""

import sys

from report_workbench.ingestion import frames

sys.modules[__name__] = frames
