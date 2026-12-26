"""Report Workbench application and its public entry points."""

from pathlib import Path

# Search the former flat module names only after the current package.
# This keeps old imports lazy without loading Dagster in CLI or domain code.
__path__.append(str(Path(__file__).with_name("_compat")))
