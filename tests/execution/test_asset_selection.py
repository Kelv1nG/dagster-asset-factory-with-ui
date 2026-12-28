import unittest

from report_workbench.dagster_backend.models import UpstreamRebuildRequired
from report_workbench.dagster_backend.selection import resolve_selection


def graph():
    return {
        "sources": {
            "feed": {"api": {"url": "https://example.com"}},
            "mail": {"outlook": {}},
            "attachment": {"attachment": {"mail": "mail"}},
        },
        "steps": {
            "raw": {"type": "excel_table", "source": "attachment"},
            "api": {"type": "json_table", "depends_on": ["source:feed"]},
            "summary": {"type": "dbt_table", "depends_on": ["raw", "api"]},
            "book": {"type": "excel_report", "depends_on": ["summary", "api"]},
            "other": {"type": "excel_report", "depends_on": ["api"]},
        },
    }


class SelectionTest(unittest.TestCase):
    def test_exact_selection(self):
        result = resolve_selection(graph(), ("book", "summary", "raw"))
        self.assertEqual(result.asset_ids, ("raw", "summary", "book"))
        self.assertEqual(
            result.external_parents,
            {"raw": ("source:attachment",), "summary": ("api",), "book": ("api",)},
        )
        self.assertEqual(
            resolve_selection(graph(), ("source:mail", "api")).asset_ids,
            ("api", "source:mail"),
        )

    def test_invalid(self):
        for ids in [(), ("api", "api"), (" ",), ("missing",), ("API",)]:
            with self.subTest(ids=ids), self.assertRaises(ValueError):
                resolve_selection(graph(), ids)
        for ref in ("missing", "book"):
            config = graph()
            config["steps"]["api"]["depends_on"] = [ref]
            with self.assertRaises(ValueError):
                resolve_selection(config, ("book",))

    def test_missing_bridge(self):
        for first, missing in [
            ("raw", ["summary"]),
            ("api", ["summary"]),
            ("source:mail", ["raw", "source:attachment", "summary"]),
        ]:
            with self.assertRaises(UpstreamRebuildRequired) as error:
                resolve_selection(graph(), (first, "book"))
            self.assertCountEqual(error.exception.asset_ids, missing)
