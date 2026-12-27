"""Packaging checks use real wheels and archives, without executing fake runtimes."""

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import excel_data_reader
from excel_data_reader import BodyPolicy

from report_workbench.distribution.artifacts import (
    archive_release,
    extract_runtime,
    validate_app_wheel,
    validate_build_id,
)
from report_workbench.packaging_smoke import check_imports
from tools.build_release import (
    build_source_wheel,
    build_wheel,
    remove_console_wrappers,
    source_identity,
    split_source_requirements,
)

ROOT = Path(__file__).resolve().parents[2]


class ReleaseBuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="wheel checks ")
        cls.addClassCleanup(cls.directory.cleanup)
        cls.wheel = build_wheel(ROOT, Path(cls.directory.name))

    def test_built_wheel_contains_ui_example_and_runtime_smoke_entry(self):
        self.assertTrue(self.wheel.name.startswith("report_workbench-"))
        validate_app_wheel(self.wheel)
        with ZipFile(self.wheel) as archive:
            names = set(archive.namelist())
            self.assertIn("report_workbench/packaging_smoke.py", names)
            self.assertIn("report_workbench/examples/monthly_sales/source.xlsx", names)
            self.assertIn(
                "report_workbench/examples/monthly_sales/template.xlsx", names
            )
            self.assertIn("report_workbench/bootstrap/launcher.ps1", names)
            self.assertIn("report_workbench/bootstrap/Workbench.psm1", names)
            self.assertIn("report_workbench/bootstrap/Open Workbench.cmd", names)
            self.assertIn("report_workbench/components/report.py", names)
            self.assertIn("report_workbench/ui.py", names)
            self.assertIn("report_workbench/__main__.py", names)
            self.assertFalse(any(name.startswith("my_project/") for name in names))
            launcher = archive.read("report_workbench/bootstrap/Workbench.psm1")
            self.assertIn(b"report_workbench.ui", launcher)
            self.assertIn(b"report_workbench.packaging_smoke", launcher)
            self.assertFalse(any("__pycache__" in name for name in names))

    def test_missing_compiled_asset_is_rejected_even_when_index_exists(self):
        with tempfile.TemporaryDirectory() as directory:
            broken = Path(directory) / "broken.whl"
            with ZipFile(self.wheel) as source, ZipFile(broken, "w") as target:
                for name in source.namelist():
                    if not name.startswith("report_workbench/ui_static/assets/"):
                        target.writestr(name, source.read(name))
            with self.assertRaisesRegex(ValueError, "asset"):
                validate_app_wheel(broken)

    def test_missing_api_module_or_offline_docs_asset_is_rejected(self):
        for omitted in (
            "report_workbench/components/report.py",
            "report_workbench/api/dependencies.py",
            "report_workbench/domain/identifiers.py",
            "report_workbench/execution/context.py",
            "report_workbench/dagster_backend/runtime.py",
            "report_workbench/dagster_backend/process_host.py",
            "report_workbench/dagster_backend/windows_job.py",
            "report_workbench/ui_static/docs-assets/swagger-ui-bundle.js",
            "report_workbench/ui_static/docs-assets/swagger-ui.css",
            "report_workbench/ui_static/docs-assets/favicon-32x32.png",
        ):
            with (
                self.subTest(omitted=omitted),
                tempfile.TemporaryDirectory() as directory,
            ):
                broken = Path(directory) / "broken.whl"
                with ZipFile(self.wheel) as source, ZipFile(broken, "w") as target:
                    for name in source.namelist():
                        if name != omitted:
                            target.writestr(name, source.read(name))
                with self.assertRaisesRegex(ValueError, "missing required files"):
                    validate_app_wheel(broken)

    def test_wheel_does_not_require_sibling_source_directories(self):
        with tempfile.TemporaryDirectory(prefix="isolated wheels ") as directory:
            wheels = [self.wheel]
            for name in ("excel-data-reader", "excel-template-writer"):
                wheels.append(build_wheel(ROOT.parent / name, Path(directory)))
            for wheel in wheels:
                with ZipFile(wheel) as archive:
                    self.assertFalse(
                        any(name.endswith(".pth") for name in archive.namelist())
                    )
                    metadata = next(
                        name
                        for name in archive.namelist()
                        if name.endswith(".dist-info/METADATA")
                    )
                    self.assertNotIn(
                        "related-repositories", archive.read(metadata).decode()
                    )
            installed = Path(directory) / "relocated packages"
            installed.mkdir()
            for wheel in wheels:
                with ZipFile(wheel) as archive:
                    archive.extractall(installed)
            code = (
                "import importlib,json,pathlib,sys; root=pathlib.Path(sys.argv[1]); "
                "sys.path.insert(0,str(root)); "
                "from report_workbench.report_workspace import ReportWorkspace; "
                "from report_workbench.execution.context import ReportWorkspace as Context; "
                "from report_workbench.periods import ReportPeriod; "
                "from report_workbench.domain.periods import ReportPeriod as Period; "
                "assert Context is ReportWorkspace and Period is ReportPeriod; "
                "from excel_data_reader import BodyPolicy; "
                "assert BodyPolicy.stop_at('END', header='column1').marker_header == 'column1'; "
                "assert BodyPolicy.stop_before('END', header='column1').marker_header == 'column1'; "
                "names=['report_workbench.api.app','report_workbench.components.report','report_workbench.ui','report_workbench.packaging_smoke','excel_data_reader','excel_template_writer']; "
                "print(json.dumps({name:pathlib.Path(importlib.import_module(name).__file__).is_relative_to(root) "
                "for name in names}))"
            )
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-c", code, str(installed)],
                cwd=directory,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(
                json.loads(result.stdout),
                {
                    "report_workbench.api.app": True,
                    "report_workbench.components.report": True,
                    "report_workbench.ui": True,
                    "report_workbench.packaging_smoke": True,
                    "excel_data_reader": True,
                    "excel_template_writer": True,
                },
            )


class ReleaseSmokeTest(unittest.TestCase):
    def test_import_check_rejects_reader_without_anchor_discovery(self):
        with (
            patch.object(Path, "is_relative_to", return_value=True),
            patch.object(
                excel_data_reader.ExcelReader, "find_values_from_anchor", None
            ),
            self.assertRaisesRegex(TypeError, "find_values_from_anchor"),
        ):
            check_imports(ROOT)

    def test_import_check_rejects_reader_without_column_patterns(self):
        with (
            patch.object(Path, "is_relative_to", return_value=True),
            patch.object(excel_data_reader, "TableQuery", side_effect=TypeError),
            self.assertRaisesRegex(ValueError, r"excel_data_reader.*column_pattern"),
        ):
            check_imports(ROOT)

    def test_import_check_rejects_reader_without_header_keyword(self):
        for method in ("stop_at", "stop_before"):
            with (
                self.subTest(method=method),
                patch.object(Path, "is_relative_to", return_value=True),
                patch.object(BodyPolicy, method, side_effect=lambda marker: None),
                self.assertRaisesRegex(
                    ValueError, rf"excel_data_reader.*{method}.*header"
                ),
            ):
                check_imports(ROOT)


class ReleaseArtifactTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def runtime_archive(self, extra=None):
        path = self.root / "runtime.tar.gz"
        with tarfile.open(path, "w:gz") as archive:
            for name, content in [("python/python.exe", b"fixture"), *(extra or [])]:
                member = tarfile.TarInfo(name)
                member.size = len(content)
                archive.addfile(member, io.BytesIO(content))
        return path, hashlib.sha256(path.read_bytes()).hexdigest()

    def test_source_provenance_is_optional_when_git_is_not_installed(self):
        with patch.dict(os.environ, {"PATH": str(self.root / "no-git")}):
            self.assertEqual(
                source_identity(self.root), {"revision": None, "dirty": None}
            )

    def test_console_wrapper_cleanup_preserves_bundled_native_executables(self):
        runtime = self.root / "python"
        scripts = runtime / "Scripts"
        scripts.mkdir(parents=True)
        (scripts / "dbt.exe").write_bytes(b"absolute build-path wrapper")
        native = scripts / "dbt-core-experimental-parser.exe"
        native.write_bytes(b"native executable")
        metadata = runtime / "Lib/site-packages/dbt_core-1.dist-info"
        metadata.mkdir(parents=True)
        (metadata / "entry_points.txt").write_text(
            "[console_scripts]\ndbt = dbt.cli.main:cli\n"
        )
        remove_console_wrappers(runtime)
        self.assertFalse((scripts / "dbt.exe").exists())
        self.assertEqual(native.read_bytes(), b"native executable")

    def test_source_only_registry_dependencies_are_built_instead_of_requested_as_binary(
        self,
    ):
        source = {
            "name": "source-only",
            "version": "1.0",
            "source": {"registry": "https://pypi.org/simple"},
            "sdist": {
                "url": "https://example.invalid/source.tar.gz",
                "hash": "sha256:" + "a" * 64,
            },
        }
        lock = {
            "package": [
                source,
                {"name": "binary-package", "version": "2.0", "wheels": [{}]},
            ]
        }
        requirements = (
            "binary-package==2.0 \\\n    --hash=sha256:" + "b" * 64 + "\n"
            "source-only==1.0 \\\n    --hash=sha256:" + "a" * 64 + "\n"
        )
        binary, to_build = split_source_requirements(requirements, lock)
        self.assertEqual(
            binary, "binary-package==2.0 \\\n    --hash=sha256:" + "b" * 64 + "\n"
        )
        self.assertEqual([package["name"] for package in to_build], ["source-only"])
        self.assertEqual(to_build[0]["sdist"]["hash"], "sha256:" + "a" * 64)

    def test_source_archive_is_verified_and_built_into_a_real_local_wheel(self):
        backend = """from zipfile import ZipFile
def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    name = "source_only-1.0-py3-none-any.whl"
    with ZipFile(wheel_directory + "/" + name, "w") as wheel:
        wheel.writestr("fixture_source.py", "VALUE = 42\\n")
        wheel.writestr("source_only-1.0.dist-info/METADATA", "Metadata-Version: 2.1\\nName: source-only\\nVersion: 1.0\\n")
        wheel.writestr("source_only-1.0.dist-info/WHEEL", "Wheel-Version: 1.0\\nGenerator: fixture\\nRoot-Is-Purelib: true\\nTag: py3-none-any\\n")
        wheel.writestr("source_only-1.0.dist-info/RECORD", "")
    return name
"""
        path = self.root / "source-only-1.0.tar.gz"
        with tarfile.open(path, "w:gz") as archive:
            for name, content in {
                "pyproject.toml": '[build-system]\nrequires = []\nbuild-backend = "backend"\nbackend-path = ["."]\n',
                "backend.py": backend,
            }.items():
                member = tarfile.TarInfo("source-only-1.0/" + name)
                data = content.encode()
                member.size = len(data)
                archive.addfile(member, io.BytesIO(data))
        package = {
            "name": "source-only",
            "version": "1.0",
            "sdist": {
                "url": path.as_uri(),
                "hash": "sha256:" + "0" * 64,
            },
        }
        with self.assertRaisesRegex(ValueError, "checksum"):
            build_source_wheel(
                package, self.root / "wheels", self.root / "bad-download"
            )
        self.assertFalse((self.root / "wheels").exists())
        package["sdist"]["hash"] = (
            "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
        )
        result = build_source_wheel(
            package, self.root / "wheels", self.root / "good-download"
        )
        wheel = self.root / "wheels" / result["wheel"]
        self.assertEqual(
            result["sha256"], hashlib.sha256(wheel.read_bytes()).hexdigest()
        )
        with ZipFile(wheel) as archive:
            self.assertEqual(archive.read("fixture_source.py"), b"VALUE = 42\n")

    def test_runtime_checksum_is_verified_before_extraction(self):
        archive, digest = self.runtime_archive()
        destination = self.root / "payload"
        with self.assertRaisesRegex(ValueError, "checksum"):
            extract_runtime(archive, destination, "0" * 64)
        self.assertFalse(destination.exists())
        extract_runtime(archive, destination, digest)
        self.assertEqual((destination / "python/python.exe").read_bytes(), b"fixture")

    def test_unsafe_runtime_members_do_not_leave_partial_payloads(self):
        for name in (
            "../escape.txt",
            "python/../../escape.txt",
            "C:/escape.txt",
            "python/../escape.txt",
        ):
            with self.subTest(name=name):
                archive, digest = self.runtime_archive([(name, b"escape")])
                destination = self.root / "payload"
                with self.assertRaises(ValueError):
                    extract_runtime(archive, destination, digest)
                self.assertFalse(destination.exists())
                self.assertFalse((self.root / "escape.txt").exists())

    def test_existing_release_archive_is_never_overwritten(self):
        payload = self.root / "payload"
        payload.mkdir()
        (payload / "release.json").write_text(json.dumps({"build_id": "0.1.0-test"}))
        runtime, digest = self.runtime_archive()
        extract_runtime(runtime, self.root / "extracted", digest)
        shutil.move(self.root / "extracted/python", payload / "python")
        archive = self.root / "workbench.zip"
        result = archive_release(payload, archive)
        self.assertEqual(result["build_id"], "0.1.0-test")
        self.assertEqual(result["size_bytes"], archive.stat().st_size)
        original = archive.read_bytes()
        with self.assertRaises(FileExistsError):
            archive_release(payload, archive)
        self.assertEqual(archive.read_bytes(), original)

    def test_build_ids_are_valid_windows_directory_names(self):
        self.assertEqual(validate_build_id("0.1.0-20261129.1"), "0.1.0-20261129.1")
        for value in (
            "../other",
            "",
            "CON",
            "AUX.zip",
            "trailing.",
            "x/y",
            "LPT1",
            "a:b",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_build_id(value)
