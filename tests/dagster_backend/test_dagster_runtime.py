"""Native services keep loopback identity and clean up independently."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

import yaml

from report_workbench.dagster_backend.runtime import DagsterRuntime, dagster_environment


class DagsterRuntimeTest(unittest.TestCase):
    def test_grpc_defaults_are_local_to_the_windows_service_and_allow_overrides(self):
        with patch.dict(os.environ):
            os.environ.pop("GRPC_EXPERIMENTS", None)
            env = dagster_environment(Path("state"))
            self.assertNotIn("GRPC_EXPERIMENTS", os.environ)
            if os.name == "nt":
                self.assertEqual(
                    env["GRPC_EXPERIMENTS"],
                    "-event_engine_client,-event_engine_listener",
                )
            else:
                self.assertNotIn("GRPC_EXPERIMENTS", env)
            os.environ["GRPC_EXPERIMENTS"] = "event_engine_client"
            self.assertEqual(
                dagster_environment(Path("state"))["GRPC_EXPERIMENTS"],
                "event_engine_client",
            )

    def test_independent_services_bootstrap_and_close_owned_trees(self):
        with tempfile.TemporaryDirectory(prefix="native runtimes ñ ") as directory:
            first = DagsterRuntime(Path(directory) / "first")
            second = DagsterRuntime(Path(directory) / "second")
            try:
                with patch.dict(
                    "os.environ",
                    {
                        "grpc_proxy": "http://127.0.0.1:1",
                        "http_proxy": "http://127.0.0.1:1",
                        "https_proxy": "http://127.0.0.1:1",
                        "no_proxy": "",
                        "no_grpc_proxy": "",
                    },
                ):
                    api = first.start()
                settings = yaml.safe_load(
                    (first.root / "state/dagster.yaml").read_text()
                )
                self.assertEqual(
                    settings["run_launcher"]["class"], "DefaultRunLauncher"
                )
                other = second.start()
                self.assertTrue(api.ready())
                self.assertTrue(other.ready())
                self.assertNotEqual(api.url, other.url)
                self.assertIs(first.start(), api)
                self.assertTrue(api.url.startswith("http://127.0.0.1:"))
                parsed = urlsplit(api.url)
                request = Request(
                    f"{parsed.scheme}://{parsed.netloc}/graphql",
                    data=json.dumps({"query": "{__typename}"}).encode(),
                    headers={"Content-Type": "application/json"},
                )
                with self.assertRaises(HTTPError) as rejected:
                    build_opener(ProxyHandler({})).open(request, timeout=2)
                self.assertIn(rejected.exception.code, {404, 405})
                first.close()
                self.assertFalse(first.alive())
                self.assertTrue(other.ready())
                second.close()
                self.assertFalse(second.alive())
            finally:
                first.close()
                second.close()

    def test_startup_failure_cleans_its_owned_process_tree(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = DagsterRuntime(Path(directory), startup_timeout=0)
            with self.assertRaisesRegex(RuntimeError, "starting"):
                runtime.start()
            self.assertFalse(runtime.alive())
            runtime.close()
