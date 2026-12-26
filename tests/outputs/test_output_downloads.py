"""A workbook's opened handle must still identify its registered path."""

import builtins
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from report_workbench.outputs.artifacts import ArtifactStore
from report_workbench.outputs.layout import OutputPolicy
from tests.report_helpers import SeededWorkspace as Workspace
from tests.report_helpers import directory_link
from tests.support.api import http


class OutputDownloadTest(unittest.TestCase):
    def test_directory_swap_between_validation_and_open_does_not_serve_foreign_bytes(
        self,
    ):
        for legacy in (False, True):
            with (
                self.subTest(legacy=legacy),
                tempfile.TemporaryDirectory() as directory,
            ):
                root = Path(directory)
                app = Workspace(root / "sandbox")
                try:
                    if legacy:
                        path = (
                            app.root
                            / "resources/monthly_sales/reports/2026-12/report.xlsx"
                        )
                        url = "/files/monthly_sales/reports/2026-12/report.xlsx"
                    else:
                        policy = OutputPolicy(root / "exports")
                        path = policy.file_path(
                            "monthly_sales", "2026-12", "reports", "report.xlsx"
                        )
                    path.parent.mkdir(parents=True)
                    path.write_bytes(b"Registered workbook")
                    if not legacy:
                        receipt = ArtifactStore(app.root).publish(
                            policy,
                            "monthly_sales",
                            "2026-12",
                            "local",
                            "report",
                            "a" * 32,
                            [("reports", path)],
                        )[0]
                        url = "/api/output-files/" + receipt["id"]
                    foreign = root / "foreign"
                    foreign.mkdir()
                    (foreign / path.name).write_bytes(b"Foreign workbook")
                    redirect = root / "redirect"
                    try:
                        directory_link(redirect, foreign)
                    except unittest.SkipTest:
                        # Without directory links, hand the real foreign file
                        # to the same opened-handle validation path directly.
                        redirect = None
                    open_file = builtins.open
                    swapped = False

                    def swap(
                        file,
                        mode="r",
                        *args,
                        target=path,
                        external=foreign,
                        link=redirect,
                        opener=open_file,
                        **kwargs,
                    ):
                        nonlocal swapped
                        if (
                            not swapped
                            and not isinstance(file, int)
                            and Path(os.fspath(file)) == target
                            and mode == "rb"
                        ):
                            if link is None:
                                file = external / target.name
                            else:
                                target.parent.rename(target.parent.with_name("moved"))
                                link.rename(target.parent)
                            handle = opener(file, mode, *args, **kwargs)
                            swapped = True
                            return handle
                        return opener(file, mode, *args, **kwargs)

                    with patch.object(builtins, "open", swap):
                        status, body = http(app, url)
                    self.assertTrue(swapped)
                    self.assertEqual(status, 404, body)
                    self.assertNotEqual(body, b"Foreign workbook")
                finally:
                    app.close()
