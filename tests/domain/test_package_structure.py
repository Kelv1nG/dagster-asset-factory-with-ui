"""Small contracts for the shared rules and the public workbench imports."""

import subprocess
import sys
import unittest
from pathlib import Path


class PackageStructureTest(unittest.TestCase):
    def test_domain_imports_without_third_party_packages(self):
        # -S excludes site-packages, including the editable install.
        source = Path(__file__).resolve().parents[2] / "src"
        subprocess.run(
            [
                sys.executable,
                "-S",
                "-c",
                """
import sys
from importlib import import_module
from pkgutil import walk_packages

sys.path.insert(0, sys.argv[1])
from report_workbench import domain

for module in walk_packages(domain.__path__, domain.__name__ + "."):
    import_module(module.name)
""",
                str(source),
            ],
            check=True,
        )

    def test_existing_workspace_and_calendar_imports_share_the_same_types(self):
        from report_workbench.business_calendar import BusinessCalendar
        from report_workbench.domain import business_calendar, identifiers
        from report_workbench.execution.context import ReportWorkspace
        from report_workbench.report_workspace import ReportWorkspace as PublicWorkspace
        from report_workbench.report_workspace import table_identifier

        self.assertIs(ReportWorkspace, PublicWorkspace)
        self.assertIs(BusinessCalendar, business_calendar.BusinessCalendar)
        self.assertIs(table_identifier, identifiers.table_identifier)

    def test_identifier_and_variant_rules(self):
        from report_workbench.domain.identifiers import table_identifier
        from report_workbench.domain.variants import validate_variants

        self.assertEqual(table_identifier("raw.sales"), '"raw"."sales"')
        for invalid in ("sales", "raw.bad-name", "raw.sales.more"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                table_identifier(invalid)
        self.assertEqual(validate_variants(["north-1", "South"]), ("north-1", "South"))
        for variants in (["north", "North"], ["NUL"], ["COM1"]):
            with self.subTest(variants=variants), self.assertRaises(ValueError):
                validate_variants(variants)
