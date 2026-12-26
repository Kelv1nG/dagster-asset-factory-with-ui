"""Compatibility alias for report_workbench.runtime.session."""

import sys

from report_workbench.runtime import session

sys.modules[__name__] = session
