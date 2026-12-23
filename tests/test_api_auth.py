import os
import tempfile
import traceback
import unittest
from pathlib import Path
from unittest.mock import patch

from requests.auth import HTTPBasicAuth

from report_workbench.api_auth import authenticator_digest, load_authenticator


class ApiAuthTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=tmp.name))
        self.file = Path(tmp.name) / "ReportWorkbench" / "authenticator.py"
        self.file.parent.mkdir()

    def test_load_preserves_auth_identity(self):
        import requests.auth

        auth = HTTPBasicAuth("abc", "test")
        with patch.object(requests.auth, "existing", auth, create=True):
            self.file.write_text("from requests.auth import existing\nAUTH = existing")
            (self.file.parent / "unused.py").write_text("raise RuntimeError()")
            digest = authenticator_digest()
            assert digest
            self.assertIs(load_authenticator(digest), auth)
            self.file.write_text("AUTH = ('new', 'new')")
            with self.assertRaisesRegex(ValueError, "changed"):
                load_authenticator(digest)

    def test_auth_is_backend_only(self):
        from fastapi.testclient import TestClient

        from report_workbench.api.app import create_app
        from tests.report_helpers import SeededWorkspace

        self.file.write_text("raise RuntimeError('sentinel-secret')")
        workspace = SeededWorkspace(self.file.parent / "sandbox")
        self.addCleanup(workspace.close)
        with TestClient(create_app(workspace)) as client:
            result = client.get("/api/workspace")
            self.assertEqual(result.status_code, 200)
            self.assertNotIn("authenticator", result.text)
            self.assertNotIn("trusted_api_origins", result.json())
            self.assertNotIn(
                "/api/trusted-origins", client.get("/openapi.json").json()["paths"]
            )
            self.assertNotIn("sentinel-secret", result.text)

    def test_only_fixed_file_is_loaded(self):
        (self.file.parent / "other.py").write_text("AUTH = ('u', 'p')")
        self.assertIsNone(authenticator_digest())
        for code in (
            "AUTH = None",
            "AUTH = str",
            "AUTH = 1",
            "OTHER = 1",
            "raise RuntimeError('sentinel-secret')",
        ):
            self.file.write_text(code)
            digest = authenticator_digest()
            assert digest
            try:
                load_authenticator(digest)
            except ValueError:
                self.assertNotIn("sentinel-secret", traceback.format_exc())
            else:
                self.fail("Expected invalid authenticator to fail")
