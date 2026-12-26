"""Owned service trees cannot outlive cleanup or their Windows owner."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import psutil

from report_workbench.dagster_backend.owned_process import OwnedProcessTree

CHILD = "import time; time.sleep(60)"
PARENT = """import json,subprocess,sys,time
from pathlib import Path
p=subprocess.Popen([sys.executable,'-c',sys.argv[2]])
Path(sys.argv[1]).write_text(json.dumps({'parent':__import__('os').getpid(),'child':p.pid}))
time.sleep(60)
"""


class OwnedProcessTest(unittest.TestCase):
    def wait_record(self, record):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if record.exists():
                return json.loads(record.read_text())
            time.sleep(0.05)
        self.fail("Owned process did not produce its startup record")

    def assert_exited(self, pid):
        try:
            psutil.Process(pid).wait(timeout=10)
        except psutil.NoSuchProcess:
            pass
        except psutil.TimeoutExpired:
            self.fail(f"Owned process {pid} survived shutdown")

    def test_close_stops_owned_children_and_preserves_another_tree(self):
        with tempfile.TemporaryDirectory(prefix="owned tree ñ ") as directory:
            root = Path(directory)
            with (root / "log.txt").open("w") as log:
                first = OwnedProcessTree.start(
                    [sys.executable, "-c", PARENT, str(root / "first.json"), CHILD],
                    cwd=root,
                    env=dict(os.environ),
                    stdout=log,
                )
                second = OwnedProcessTree.start(
                    [sys.executable, "-c", PARENT, str(root / "second.json"), CHILD],
                    cwd=root,
                    env=dict(os.environ),
                    stdout=log,
                )
                try:
                    owned = self.wait_record(root / "first.json")
                    other = self.wait_record(root / "second.json")
                    first.close()
                    first.close()
                    for pid in owned.values():
                        self.assert_exited(pid)
                    self.assertIsNone(second.poll())
                    self.assertTrue(psutil.pid_exists(other["parent"]))
                finally:
                    first.close()
                    second.close()

    @unittest.skipUnless(os.name == "nt", "Windows Job Object owner-crash behavior")
    def test_owner_crash_kills_service_and_grandchildren(self):
        with tempfile.TemporaryDirectory(prefix="crash owner ") as directory:
            root = Path(directory)
            code = """import os,sys,time
from pathlib import Path
from report_workbench.dagster_backend.owned_process import OwnedProcessTree
log=open(sys.argv[2],'w')
tree=OwnedProcessTree.start([sys.executable,'-c',sys.argv[3],sys.argv[1],sys.argv[4]],cwd=Path(sys.argv[2]).parent,env=dict(os.environ),stdout=log)
while not Path(sys.argv[1]).exists(): time.sleep(.05)
os._exit(7)
"""
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    code,
                    str(root / "pids.json"),
                    str(root / "log.txt"),
                    PARENT,
                    CHILD,
                ]
            )
            try:
                record = self.wait_record(root / "pids.json")
                self.assertEqual(process.wait(timeout=15), 7)
                for pid in record.values():
                    self.assert_exited(pid)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
