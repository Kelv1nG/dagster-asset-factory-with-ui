"""Build and verify a portable Windows release; publication is a separate action."""

import argparse
import configparser
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name, parse_wheel_filename

from report_workbench.addons import BUNDLED_MANIFEST, BUNDLED_UI, CONFIG_ENV, HASH_ENV
from report_workbench.distribution.artifacts import (
    archive_release,
    extract_runtime,
    file_hash,
    validate_app_wheel,
    validate_build_id,
)

ROOT = Path(__file__).resolve().parents[1]


class EntryPoints(configparser.ConfigParser):
    def optionxform(self, optionstr: str) -> str:
        return optionstr


def build_wheel(source: Path, output: Path) -> Path:
    """Build a real wheel, refusing an ambiguous or pre-existing output."""
    config = tomllib.loads((source / "pyproject.toml").read_text(encoding="utf-8"))
    package = config["project"]["name"].replace("-", "_")
    version = config["project"]["version"]
    output.mkdir(parents=True, exist_ok=True)
    pattern = f"{package}-{version}-*.whl"
    if list(output.glob(pattern)):
        raise FileExistsError(f"Wheel output already contains {package} {version}")
    subprocess.run(
        [
            "uv",
            "build",
            "--wheel",
            "--python",
            sys.executable,
            "--out-dir",
            str(output.resolve()),
            "--no-create-gitignore",
            str(source.resolve()),
        ],
        check=True,
        cwd=ROOT,
    )
    matches = list(output.glob(pattern))
    if len(matches) != 1:
        raise ValueError(f"Expected exactly one built wheel for {package} {version}")
    return matches[0]


def isolated_environment() -> dict[str, str]:
    """Keep acceptance independent of Python/user environments and developer tools."""
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("PYTHON")
        and not key.upper().startswith("WORKBENCH_ADDONS_")
    }
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1", PYTHONUTF8="1")
    system = Path(env.get("SYSTEMROOT", env.get("SystemRoot", r"C:\Windows")))
    env["PATH"] = os.pathsep.join((str(system / "System32"), str(system)))
    return env


def split_source_requirements(requirements: str, lock: dict) -> tuple[str, list[dict]]:
    """Keep wheel-backed pins; build active source-only pins on the build machine."""
    source_only = {
        (package["name"], package["version"]): package
        for package in lock["package"]
        if package.get("source", {}).get("registry")
        and package.get("sdist")
        and not package.get("wheels")
    }
    blocks: list[list[str]] = []
    for line in requirements.splitlines(keepends=True):
        if line and not line[0].isspace():
            blocks.append([])
        if not blocks:
            blocks.append([])
        blocks[-1].append(line)
    binary, sources = [], []
    for block in blocks:
        first = block[0].strip().removesuffix("\\").strip()
        match = re.match(r"([A-Za-z0-9_.-]+)==([^ ;\\]+)", first)
        key = (re.sub(r"[-_.]+", "-", match[1]).lower(), match[2]) if match else None
        if key in source_only:
            requirement = Requirement(first)
            if requirement.marker is None or requirement.marker.evaluate():
                sources.append(source_only[key])
        else:
            binary.extend(block)
    return "".join(binary), sources


def build_source_wheel(package: dict, output: Path, downloads: Path) -> dict:
    """Verify a locked sdist before asking its PEP 517 backend to produce a wheel."""
    source = package["sdist"]
    downloads.mkdir(parents=True, exist_ok=True)
    archive = downloads / Path(urlparse(source["url"]).path).name
    with (
        urllib.request.urlopen(source["url"], timeout=60) as response,
        archive.open("xb") as stream,
    ):
        shutil.copyfileobj(response, stream)
    expected = source["hash"].removeprefix("sha256:")
    if file_hash(archive) != expected:
        raise ValueError(
            f"Source checksum does not match uv.lock for {package['name']}"
        )
    output.mkdir(parents=True, exist_ok=True)
    pattern = f"{package['name'].replace('-', '_')}-{package['version']}-*.whl"
    if list(output.glob(pattern)):
        raise FileExistsError(f"Wheel output already contains {package['name']}")
    subprocess.run(
        [
            "uv",
            "build",
            "--wheel",
            "--python",
            sys.executable,
            "--out-dir",
            str(output),
            "--no-create-gitignore",
            str(archive),
        ],
        check=True,
    )
    matches = list(output.glob(pattern))
    if len(matches) != 1:
        raise ValueError(f"Expected one built registry wheel for {package['name']}")
    return {
        "name": package["name"],
        "version": package["version"],
        "sdist_sha256": expected,
        "wheel": matches[0].name,
        "sha256": file_hash(matches[0]),
    }


def source_identity(source: Path) -> dict:
    if shutil.which("git") is None:
        return {"revision": None, "dirty": None}
    revision = subprocess.run(
        ["git", "-C", str(source), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    dirty = subprocess.run(
        ["git", "-C", str(source), "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=False,
    )
    return {
        "revision": revision.stdout.strip() if revision.returncode == 0 else None,
        "dirty": bool(dirty.stdout.strip()) if dirty.returncode == 0 else None,
    }


def remove_console_wrappers(python: Path) -> None:
    """Discard generated entry points while retaining wheel-installed native tools."""
    for path in (python / "Lib/site-packages").glob("*.dist-info/entry_points.txt"):
        metadata = EntryPoints(interpolation=None)
        metadata.read(path, encoding="utf-8")
        for section in ("console_scripts", "gui_scripts"):
            if metadata.has_section(section):
                for name in metadata[section]:
                    for suffix in ("", ".exe", "-script.py", "-script.pyw"):
                        (python / "Scripts" / f"{name}{suffix}").unlink(missing_ok=True)


def write_notices(python: Path, destination: Path) -> None:
    query = (
        "import importlib.metadata as m, json; "
        "print(json.dumps(sorted([(d.metadata['Name'],d.version,"
        "d.metadata.get('License-Expression') or d.metadata.get('License') or 'See package license files') "
        "for d in m.distributions()])))"
    )
    result = subprocess.run(
        [str(python), "-I", "-B", "-c", query],
        capture_output=True,
        text=True,
        check=True,
        env=isolated_environment(),
    )
    packages = json.loads(result.stdout)
    notices = [
        "Report Workbench bundled third-party packages",
        "Python license files are included with python/. Package license files are retained",
        "under python/Lib/site-packages/<distribution>.dist-info (including licenses/).",
        "",
    ]
    notices += [
        f"{name} {version}\n{license_text}\n"
        for name, version, license_text in packages
    ]
    destination.write_text("\n".join(notices), encoding="utf-8")


def workplace_wheels(paths: tuple[Path, ...], locked) -> tuple[Path, ...]:
    """Keep private distributions separate from every core lockfile pin."""
    seen = {canonicalize_name(name) for name in locked}
    wheels = []
    for path in paths:
        wheel = path.expanduser().resolve(strict=True)
        name, *_ = parse_wheel_filename(wheel.name)
        if name in seen:
            raise ValueError(
                f"Workplace wheel {name!r} conflicts with another packaged dependency"
            )
        seen.add(name)
        wheels.append(wheel)
    return tuple(wheels)


def build_release(
    build_id: str,
    output: Path,
    runtime_archive: Path | None = None,
    staging_root: Path | None = None,
    *,
    addons_config: Path | None = None,
    addon_wheel: tuple[Path, ...] = (),
) -> Path:
    """Build on Windows and emit an archive only after relocated native acceptance."""
    validate_build_id(build_id)
    if os.name != "nt" or platform.machine().lower() not in {"amd64", "x86_64"}:
        raise RuntimeError("Build Windows x64 releases on a Windows x64 machine")
    if addon_wheel and addons_config is None:
        raise ValueError("--addon-wheel requires --addons-config")
    if addons_config is not None:
        addons_config = addons_config.expanduser().resolve(strict=True)
    pin = json.loads((ROOT / "packaging/runtime.json").read_text(encoding="utf-8"))
    output = output.resolve()
    if addons_config is not None and output.is_relative_to(ROOT):
        raise ValueError(
            "Choose a workplace release output directory outside the core checkout"
        )
    output = output / build_id
    output.mkdir(parents=True, exist_ok=False)
    frontend_env = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith("WORKBENCH_ADDONS_")
    }
    for command in ("ci", "test"):
        subprocess.run(
            ["npm.cmd", command, "--prefix", "frontend"],
            cwd=ROOT,
            check=True,
            env=frontend_env,
        )
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    locked = {package["name"]: package["version"] for package in lock["package"]}
    private = workplace_wheels(addon_wheel, locked)
    if staging_root is not None:
        staging_root = staging_root.expanduser().resolve()
        staging_root.mkdir(parents=True, exist_ok=True)
    # A repository/build-ID prefix can exceed Windows path limits before any
    # app is launched. Stage in a compact local temporary directory instead.
    with tempfile.TemporaryDirectory(prefix="wb-", dir=staging_root) as directory:
        stage = Path(directory)
        wheels = stage / "wheels"
        packaged_config = stage / BUNDLED_MANIFEST
        workplace_ui = stage / BUNDLED_UI
        addons_digest = None
        if addons_config is not None:
            shutil.copyfile(addons_config, packaged_config)
            addons_digest = file_hash(packaged_config)
            subprocess.run(
                ["npm.cmd", "run", "build", "--prefix", "frontend"],
                cwd=ROOT,
                check=True,
                env={
                    **frontend_env,
                    CONFIG_ENV: str(addons_config),
                    HASH_ENV: addons_digest,
                    "WORKBENCH_ADDONS_STATIC_ROOT": str(workplace_ui),
                },
            )
        sources = [ROOT]
        config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        sources += [
            (ROOT / item["path"]).resolve()
            for item in config["tool"]["uv"]["sources"].values()
        ]
        built = []
        for source in sources:
            project = tomllib.loads(
                (source / "pyproject.toml").read_text(encoding="utf-8")
            )["project"]
            name = project["name"].replace("_", "-")
            if locked.get(name) != project["version"]:
                raise ValueError(f"Source version for {name} does not match uv.lock")
            wheel = build_wheel(source, wheels)
            built.append(
                {
                    "name": name,
                    "wheel": wheel.name,
                    "sha256": file_hash(wheel),
                    **source_identity(source),
                }
            )
        app_wheel = next(wheels.glob("report_workbench-*.whl"))
        validate_app_wheel(app_wheel)
        requirements = stage / "production.txt"
        subprocess.run(
            [
                "uv",
                "export",
                "--frozen",
                "--no-dev",
                "--no-default-groups",
                "--no-emit-local",
                "--no-header",
                "--no-annotate",
                "--output-file",
                str(requirements),
            ],
            cwd=ROOT,
            check=True,
        )
        binary, sources_to_build = split_source_requirements(
            requirements.read_text(encoding="utf-8"), lock
        )
        requirements.write_text(binary, encoding="utf-8")
        built_registry = [
            build_source_wheel(package, wheels, stage / "sdists")
            for package in sources_to_build
        ]
        if runtime_archive is None:
            runtime_archive = stage / "runtime.tar.gz"
            print(f"Downloading pinned Python {pin['python_version']}...", flush=True)
            with (
                urllib.request.urlopen(pin["url"], timeout=60) as response,
                runtime_archive.open("xb") as stream,
            ):
                shutil.copyfileobj(response, stream)
        payload = stage / "payload"
        extract_runtime(runtime_archive, payload, pin["sha256"])
        if addons_digest is not None:
            packaged_config.rename(payload / BUNDLED_MANIFEST)
            workplace_ui.rename(payload / BUNDLED_UI)
        python = payload / "python/python.exe"
        subprocess.run(
            [
                "uv",
                "pip",
                "install",
                "--python",
                str(python),
                "--system",
                "--only-binary",
                ":all:",
                "--require-hashes",
                "--no-deps",
                "-r",
                str(requirements),
            ],
            check=True,
        )
        subprocess.run(
            [
                "uv",
                "pip",
                "install",
                "--python",
                str(python),
                "--system",
                "--no-deps",
                "--no-index",
                *[str(path) for path in (*sorted(wheels.glob("*.whl")), *private)],
            ],
            check=True,
        )
        # Generated console launchers encode the build path. Application code uses
        # Python module entry points instead, so none of these wrappers is shipped.
        remove_console_wrappers(payload / "python")
        for path in (payload / "python/Lib/site-packages").glob(
            "*.dist-info/direct_url.json"
        ):
            path.unlink()
        write_notices(python, payload / "THIRD-PARTY-NOTICES.txt")
        served_ui = (
            (payload / BUNDLED_UI)
            if addons_digest
            else ROOT / "src/report_workbench/ui_static"
        )
        metadata = {
            "schema": 1,
            "platform": "win-x64",
            "build_id": build_id,
            "built_at": datetime.now(UTC).isoformat(),
            "runtime": pin,
            "dependency_lock_sha256": file_hash(ROOT / "uv.lock"),
            "frontend_lock_sha256": file_hash(ROOT / "frontend/package-lock.json"),
            "frontend_assets": {
                path.relative_to(served_ui).as_posix(): file_hash(path)
                for path in sorted(served_ui.rglob("*"))
                if path.is_file()
            },
            "wheels": built,
            "built_registry_wheels": built_registry,
        }
        if addons_digest is not None:
            metadata["addons_sha256"] = addons_digest
            metadata["addon_wheels"] = [
                {"name": wheel.name, "sha256": file_hash(wheel)} for wheel in private
            ]
        (payload / "release.json").write_text(
            json.dumps(metadata, indent=2), encoding="utf-8"
        )
        relocated = stage / "relocated runtime with spaces"
        payload.rename(relocated)
        receipt = output / "acceptance.json"
        subprocess.run(
            [
                str(relocated / "python/python.exe"),
                "-I",
                "-B",
                "-m",
                "report_workbench.packaging_smoke",
                "--release",
                str(relocated),
                "--workspace",
                str(stage / "acceptance sandbox"),
                "--receipt",
                str(receipt),
            ],
            cwd=stage,
            env=isolated_environment(),
            check=True,
        )
        metadata["acceptance"] = json.loads(receipt.read_text(encoding="utf-8"))
        (relocated / "release.json").write_text(
            json.dumps(metadata, indent=2), encoding="utf-8"
        )
        archive = output / "workbench-win-x64.zip"
        manifest = archive_release(relocated, archive)
        (output / "manifest.json").write_text(
            json.dumps(manifest, indent=2), encoding="utf-8"
        )
        (output / "release.json").write_text(
            json.dumps(metadata, indent=2), encoding="utf-8"
        )
    print(f"Verified release archive: {archive}", flush=True)
    return archive


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-id", required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "dist/releases")
    parser.add_argument(
        "--runtime-archive",
        type=Path,
        help="Previously downloaded archive; its pinned SHA-256 is still verified",
    )
    parser.add_argument(
        "--staging-root",
        type=Path,
        help="Optional short local directory for build staging",
    )
    parser.add_argument("--addons-config", type=Path, help="Workplace add-ons manifest")
    parser.add_argument(
        "--addon-wheel",
        type=Path,
        action="append",
        default=[],
        help="Private wheel to bundle",
    )
    args = parser.parse_args()
    build_release(
        args.build_id,
        args.output,
        args.runtime_archive,
        args.staging_root,
        addons_config=args.addons_config,
        addon_wheel=tuple(args.addon_wheel),
    )


if __name__ == "__main__":
    main()
