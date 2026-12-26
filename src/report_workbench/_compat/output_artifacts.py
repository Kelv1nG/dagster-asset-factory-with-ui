"""Compatibility alias for report_workbench.outputs.artifacts."""

import sys

from report_workbench.outputs import artifacts

sys.modules[__name__] = artifacts
