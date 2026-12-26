"""Compatibility alias for report_workbench.reports.yaml."""

import sys

from report_workbench.reports import yaml

sys.modules[__name__] = yaml
