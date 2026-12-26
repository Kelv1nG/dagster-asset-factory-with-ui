"""Compatibility alias for report_workbench.distribution.artifacts."""

import sys

from report_workbench.distribution import artifacts

sys.modules[__name__] = artifacts
