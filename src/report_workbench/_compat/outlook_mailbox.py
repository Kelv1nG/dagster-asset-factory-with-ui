"""Compatibility alias for report_workbench.ingestion.outlook.mailbox."""

import sys

from report_workbench.ingestion.outlook import mailbox

if __name__ == "__main__":
    mailbox.main()
else:
    sys.modules[__name__] = mailbox
