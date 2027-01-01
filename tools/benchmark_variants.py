"""Run from the checkout with python -m tools.benchmark_variants."""

import json
import tempfile
import time
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import psutil
from openpyxl import Workbook, load_workbook

from report_workbench.execution.settings import ExecutionSettings
from report_workbench.workspace import Workspace

REPORT = "monthly_sales"
MONTH = "2026-10"
VARIANTS = list("ABCDE")
MIB = 1024**2


class ProcessSample:
    """Sum process counter deltas, retaining the last sample for exited children."""

    def __init__(self):
        self.parent = psutil.Process()
        self.previous = {}
        self.cpu = self.read = self.written = self.peak = 0
        self.sample(baseline=True)

    def sample(self, *, baseline=False):
        rss = 0
        for proc in [self.parent, *self.parent.children(recursive=True)]:
            try:
                with proc.oneshot():
                    key = (proc.pid, proc.create_time())
                    cpu = proc.cpu_times()
                    io = proc.io_counters()
                    rss += proc.memory_info().rss
            except psutil.NoSuchProcess:
                continue
            values = (cpu.user + cpu.system, io.read_bytes, io.write_bytes)
            before = self.previous.get(key, (0, 0, 0))
            if not baseline:
                self.cpu += values[0] - before[0]
                self.read += values[1] - before[1]
                self.written += values[2] - before[2]
            self.previous[key] = values
        self.peak = max(self.peak, rss)


def prepare(workspace: Workspace, limit: int):
    book = Workbook()
    book.active.append(["{{ run.variant }}", "{{ inputs.sales[0].region }}"])
    book.save(workspace.report_path(REPORT) / "template.xlsx")
    book.close()
    draft = workspace.report(REPORT)
    cfg = draft["configuration"]
    cfg["variants"] = VARIANTS
    cfg["sources"]["sales_pack"]["scope"] = "shared"
    cfg["steps"] = {k: cfg["steps"][k] for k in ("raw", "report")}
    cfg["steps"]["raw"]["scope"] = "shared"
    cfg["steps"]["report"]["depends_on"] = ["raw"]
    draft["sql"] = {}
    workspace.save(REPORT, draft)
    workspace.batch_runs.configure(
        ExecutionSettings(max_concurrent_runs=limit, max_concurrent_outlook=1)
    )


def measure(root: Path, limit: int):
    with closing(Workspace(root, seed_examples=True)) as workspace:
        prepare(workspace, limit)
        workspace.start_engine()
        usage = ProcessSample()
        started = time.monotonic()
        batch = workspace.batch_runs.create(
            uuid4(), MONTH, [{"report_id": REPORT, "location": "local"}]
        )
        peak_slots = 0
        while True:
            usage.sample()
            slots = sum(
                item["status"] in {"STARTING", "RUNNING"}
                for item in batch["items"] + batch["preparations"]
            )
            peak_slots = max(peak_slots, slots)
            elapsed = time.monotonic() - started
            if slots > limit or batch["status"] == "PAUSED" or elapsed > 600:
                raise RuntimeError(f"Batch stalled or exceeded limit {limit}: {batch}")
            if batch["status"] == "COMPLETE":
                break
            time.sleep(0.25)
            current = workspace.batch_runs.get(batch["id"])
            if current is None:
                raise RuntimeError("Batch journal disappeared")
            batch = current
        (prep,) = batch["preparations"]
        if prep["status"] != "SUCCESS" or not prep["shared_versions"]:
            raise RuntimeError(f"Shared preparation failed: {prep}")
        outputs = {}
        for item in batch["items"]:
            if (
                item["status"] != "SUCCESS"
                or item["shared_versions"] != prep["shared_versions"]
            ):
                raise RuntimeError(f"Variant failed or read different inputs: {item}")
            variant = item["variant"]
            path = (
                root
                / "output"
                / REPORT
                / MONTH
                / variant
                / "reports"
                / f"{REPORT}.xlsx"
            )
            with closing(load_workbook(path, read_only=True)) as result:
                rows = list(result.active.values)
                if len(rows) != 1 or rows[0][0] != variant or not rows[0][1]:
                    raise RuntimeError(f"Unexpected workbook for {variant}: {rows}")
                outputs[variant] = rows
        if list(outputs) != VARIANTS:
            raise RuntimeError("Missing variant outputs")
        metrics = {
            "limit": limit,
            "peak_slots": peak_slots,
            "elapsed_s": round(elapsed, 2),
            "cpu_s": round(usage.cpu, 2),
            "peak_rss_mib": round(usage.peak / MIB, 1),
            "read_mib": round(usage.read / MIB, 1),
            "write_mib": round(usage.written / MIB, 1),
        }
        return metrics, outputs


def main():
    baseline = None
    for limit in (1, 2, 3, 5):
        with tempfile.TemporaryDirectory(prefix="variant-bench-") as temp:
            metrics, outputs = measure(Path(temp), limit)
        if baseline is None:
            baseline = outputs
        if outputs != baseline:
            raise RuntimeError(
                f"Workbooks differ from the sequential run at limit {limit}"
            )
        print(json.dumps({**metrics, "outputs_verified": True}), flush=True)


if __name__ == "__main__":
    main()
