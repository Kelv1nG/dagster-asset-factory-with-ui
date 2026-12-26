"""Compatibility alias for report_workbench.ingestion.outlook.publication."""

import sys

from report_workbench.ingestion.outlook import publication

sys.modules[__name__] = publication
