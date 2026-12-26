"""Explicit maintainer publication and rollback of immutable Windows releases."""

import argparse
import json
import os
import re
import shutil
import stat
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath, PureWindowsPath
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from report_workbench.distribution.artifacts import file_hash, validate_build_id

ARCHIVE = "workbench-win-x64.zip"


def initialize_feed(
    feed: Path, shared_reports: str | None = None, bootstrap_source: Path | None = None
) -> dict:
    """Install the stable entry point once; deployment and publication stay explicit."""
    if bootstrap_source is None:
        installed = Path(__file__).parent / "bootstrap"
        bootstrap_source = (
            installed
            if installed.is_dir()
            else Path(__file__).resolve().parents[2] / "packaging/launcher"
        )
    names = ("Workbench.psm1", "launcher.ps1", "Open Workbench.cmd")
    contents = {name: (bootstrap_source / name).read_bytes() for name in names}
    deployment = {"schema": 1, "shared_reports_path": shared_reports}
    feed = feed.expanduser().resolve()
    feed.mkdir(parents=True, exist_ok=True)
    with publication_lock(feed):
        # Inspect every conflict before creating any new public entry point.
        for name, data in contents.items():
            target = feed / name
            if target.exists() and target.read_bytes() != data:
                raise FileExistsError(
                    f"Existing bootstrap differs: {target}. Update bootstrap separately."
                )
        defaults = feed / "deployment.json"
        if (
            defaults.exists()
            and json.loads(defaults.read_text(encoding="utf-8")) != deployment
        ):
            raise FileExistsError(
                "Existing deployment defaults differ; initialization will not replace them"
            )
        for name, data in contents.items():
            target = feed / name
            if not target.exists():
                with target.open("xb") as output:
                    output.write(data)
                    output.flush()
                    os.fsync(output.fileno())
        if not defaults.exists():
            atomic_json(defaults, deployment)
    return {"feed": str(feed), "bootstrap": list(names), "deployment": deployment}


def read_archive(path: Path) -> dict:
    """Validate package identity, safe members, and recorded native acceptance."""
    try:
        with ZipFile(path) as package:
            names = set()
            for info in package.infolist():
                member = PurePosixPath(info.filename)
                normalized = member.as_posix().casefold().rstrip("/")
                if (
                    member.is_absolute()
                    or PureWindowsPath(info.filename).drive
                    or ".." in member.parts
                    or "\\" in info.filename
                    or any(
                        ":" in part or part.endswith((".", " "))
                        for part in member.parts
                    )
                    or normalized in names
                    or stat.S_IFMT(info.external_attr >> 16) == stat.S_IFLNK
                ):
                    raise ValueError(f"Unsafe release archive member: {info.filename}")
                names.add(normalized)
            if "python/python.exe" not in names:
                raise ValueError("Release archive has no bundled Windows interpreter")
            if corrupt := package.testzip():
                raise ValueError(f"Release archive failed CRC validation: {corrupt}")
            metadata = json.loads(package.read("release.json").decode("utf-8"))
        if (
            not isinstance(metadata, dict)
            or metadata.get("schema") != 1
            or metadata.get("platform") != "win-x64"
        ):
            raise ValueError("Release archive has unsupported metadata")
        build_id = validate_build_id(metadata["build_id"])
        acceptance = metadata.get("acceptance", {})
        if (
            acceptance.get("native_windows") is not True
            or acceptance.get("build_id") != build_id
            or acceptance.get("report") != "passed"
            or acceptance.get("report_total") != 1400
            or acceptance.get("output_workbooks") not in (6, 9)
            or acceptance.get("payload_unchanged") is not True
            or acceptance.get("python_version")
            != metadata.get("runtime", {}).get("python_version")
        ):
            raise ValueError("Release is missing successful native Windows acceptance")
        return metadata
    except (BadZipFile, KeyError, TypeError, AttributeError) as error:
        raise ValueError(f"Invalid release archive: {path.name}") from error


@contextmanager
def publication_lock(feed: Path) -> Iterator[None]:
    with (feed / ".publication.lock").open("a+b") as handle:
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ValueError(
                "Another publication is in progress for this feed"
            ) from error
        yield


def atomic_json(path: Path, value: dict) -> None:
    temporary = path.with_name(f".{path.stem}-{uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8") as output:
            json.dump(value, output, indent=2)
            output.flush()
            os.fsync(output.fileno())
        # Short-lived Windows readers can temporarily deny replacement. Never
        # truncate the visible pointer; a failed replacement retains the old one.
        deadline = time.monotonic() + 5
        while True:
            try:
                temporary.replace(path)
                break
            except PermissionError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
    finally:
        temporary.unlink(missing_ok=True)


def release_folder(feed: Path, build_id: str) -> Path:
    folder = feed / "releases" / validate_build_id(build_id)
    if not folder.resolve().is_relative_to(feed.resolve()):
        raise ValueError("Release directory escapes the deployment feed")
    return folder


def publish_release(archive: Path, feed: Path) -> dict:
    metadata = read_archive(archive)
    digest, size = file_hash(archive), archive.stat().st_size
    feed = feed.expanduser().resolve()
    feed.mkdir(parents=True, exist_ok=True)
    with publication_lock(feed):
        folder = release_folder(feed, metadata["build_id"])
        folder.mkdir(parents=True, exist_ok=False)
        completed = False
        try:
            target = folder / ARCHIVE
            with archive.open("rb") as source, target.open("xb") as destination:
                shutil.copyfileobj(source, destination)
                destination.flush()
                os.fsync(destination.fileno())
            if target.stat().st_size != size or file_hash(target) != digest:
                raise ValueError("Uploaded release checksum does not match the source")
            if read_archive(target) != metadata:
                raise ValueError("Release metadata changed during upload")
            manifest = {
                "schema": 1,
                "build_id": metadata["build_id"],
                "platform": "win-x64",
                "archive": f"releases/{metadata['build_id']}/{ARCHIVE}",
                "sha256": digest,
                "size_bytes": size,
            }
            atomic_json(folder / "manifest.json", manifest)
            completed = True
            atomic_json(feed / "current.json", manifest)
            return manifest
        except Exception:
            if not completed:
                shutil.rmtree(folder)
            raise


def select_release(build_id: str, feed: Path) -> dict:
    feed = feed.expanduser().resolve()
    with publication_lock(feed):
        folder = release_folder(feed, build_id)
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        expected = f"releases/{build_id}/{ARCHIVE}"
        if (
            manifest.get("schema") != 1
            or manifest.get("build_id") != build_id
            or manifest.get("platform") != "win-x64"
            or manifest.get("archive") != expected
            or not re.fullmatch(r"[0-9a-f]{64}", str(manifest.get("sha256", "")))
            or type(manifest.get("size_bytes")) is not int
            or manifest["size_bytes"] <= 0
        ):
            raise ValueError("Invalid retained release manifest")
        archive = folder / ARCHIVE
        if (
            archive.stat().st_size != manifest["size_bytes"]
            or file_hash(archive) != manifest["sha256"]
        ):
            raise ValueError("Retained release checksum failed verification")
        if read_archive(archive)["build_id"] != build_id:
            raise ValueError("Retained archive has a different build identity")
        atomic_json(feed / "current.json", manifest)
        return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    initialize = commands.add_parser(
        "init", help="Install a stable bootstrap into a deployment folder once"
    )
    initialize.add_argument("--feed", type=Path, required=True)
    initialize.add_argument(
        "--shared-reports",
        help="Optional initial default report folder for new sandboxes",
    )
    publish = commands.add_parser(
        "publish", help="Upload a new immutable release and select it"
    )
    publish.add_argument("--archive", type=Path, required=True)
    publish.add_argument("--feed", type=Path, required=True)
    rollback = commands.add_parser(
        "rollback", help="Verify and select a retained release"
    )
    rollback.add_argument("--build-id", required=True)
    rollback.add_argument("--feed", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "init":
            result = initialize_feed(args.feed, args.shared_reports)
        elif args.command == "publish":
            result = publish_release(args.archive, args.feed)
        else:
            result = select_release(args.build_id, args.feed)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Release operation failed: {error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
