"""Report topology and exact selections require no Dagster instance or files."""

import unittest

from report_workbench.domain.report_graph import MissingIntermediates, ReportGraph


def report():
    return {
        "sources": {
            "file": {"attachment": {"mail": "mail"}},
            "mail": {"outlook": {}},
            "feed": {"api": {}},
        },
        "steps": {
            "book": {"type": "excel_report", "depends_on": ["joined"]},
            "joined": {"type": "dbt_table", "depends_on": ["raw", "rates"]},
            "raw": {"type": "excel_table", "source": "file"},
            "rates": {"type": "json_table", "depends_on": ["source:feed"]},
            "control": {"type": "excel_table"},
        },
        "checks": {"joined": {"compare": {"sql": "from inputs.control"}}},
    }


class ReportGraphTest(unittest.TestCase):
    def test_order_is_stable_and_source_edges_are_bidirectional(self):
        config = report()
        graph = ReportGraph.from_config(config)
        for collection in ("sources", "steps"):
            config[collection] = dict(reversed(config[collection].items()))
        self.assertEqual(graph.asset_ids, ReportGraph.from_config(config).asset_ids)
        self.assertEqual(graph.parents["joined"], ("raw", "rates"))
        self.assertEqual(graph.children["source:mail"], ("source:file",))
        self.assertEqual(graph.children["source:file"], ("raw",))
        self.assertEqual(graph.children["control"], ())
        self.assertEqual(
            graph.ancestors({"book"}), set(graph.asset_ids) - {"book", "control"}
        )
        for name, parents in graph.parents.items():
            for parent in parents:
                self.assertLess(
                    graph.asset_ids.index(parent), graph.asset_ids.index(name)
                )
                self.assertIn(name, graph.children[parent])

    def test_exact_selection_keeps_external_parents_and_reports_every_gap(self):
        graph = ReportGraph.from_config(report())
        selection = graph.select(("book", "raw", "joined"))
        self.assertEqual(selection.asset_ids, ("raw", "joined", "book"))
        self.assertEqual(
            selection.external_parents,
            {
                "raw": ("source:file",),
                "joined": ("rates",),
                "book": (),
            },
        )
        with self.assertRaises(MissingIntermediates) as caught:
            graph.select(("source:mail", "book", "source:feed"))
        self.assertEqual(
            caught.exception.asset_ids, ("joined", "rates", "raw", "source:file")
        )
        for selection_ids in ((), ("unknown",), ("book", "book")):
            with (
                self.subTest(selection_ids=selection_ids),
                self.assertRaises(ValueError),
            ):
                graph.select(selection_ids)

    def test_unknown_references_self_edges_and_cycles_fail_even_outside_selection(self):
        for node, field, invalid, message in (
            ("raw", "source", "unknown", "Unknown source"),
            ("rates", "depends_on", ["source:missing"], "Unknown source"),
            ("book", "depends_on", ["missing"], "Unknown dependency"),
            ("book", "depends_on", ["book"], "depend on itself"),
            ("joined", "depends_on", ["book"], "cycle"),
        ):
            config = report()
            config["steps"][node][field] = invalid
            with (
                self.subTest(node=node, invalid=invalid),
                self.assertRaisesRegex(ValueError, message),
            ):
                ReportGraph.from_config(config)
        config = report()
        del config["sources"]["mail"]
        with self.assertRaisesRegex(ValueError, "mail"):
            ReportGraph.from_config(config)

    def test_large_chain_does_not_require_recursive_traversal(self):
        chain = {"n0": {"type": "excel_table"}}
        for idx in range(1, 1500):
            chain[f"n{idx}"] = {"type": "dbt_table", "depends_on": [f"n{idx - 1}"]}
        graph = ReportGraph.from_config({"steps": chain})
        self.assertEqual(len(graph.ancestors({"n1499"})), 1499)
