import unittest
from tempfile import TemporaryDirectory

from dagster.components.core.component_tree import ComponentTreeException

from tests.test_report_component import load_report


class EmailTableTests(unittest.TestCase):
    def test_required_headers_and_exactly_one_mail_parent(self):
        step = {
            "type": "email_table",
            "depends_on": ["source:mail"],
            "required_headers": ["Region"],
            "target_table": "inputs.sales",
        }
        with TemporaryDirectory() as folder:
            for change in (
                {"required_headers": []},
                {"required_headers": [" "]},
                {"required_headers": ["Region", " region "]},
                {"depends_on": []},
                {"depends_on": ["source:book"]},
                {"depends_on": ["source:mail", "source:mail"]},
                {"occurrence": 0},
                {"header_row": 0},
                {"header_row_end": 2},
                {"header_row": 3, "header_row_end": 2},
                {"mappings": [{"source": "Region", "data_type": "NOT_A_TYPE"}]},
            ):
                with (
                    self.subTest(change=change),
                    self.assertRaises(ComponentTreeException),
                ):
                    load_report(
                        folder,
                        report_id="daily",
                        sources={
                            "mail": {"outlook": {"subject": ["Hello"]}},
                            "book": {"path": "file.xlsx"},
                        },
                        steps={"sales": {**step, **change}},
                    )

    def test_grouped_headers_match_before_selection_and_preview(self):
        from report_workbench.components.email_table import preview_tables, select_table

        html = b"""<table><tr><td colspan="8">Report</td></tr>
            <tr><th rowspan="2">Region</th><th colspan="2">Header A</th><th colspan="2">Header B</th></tr>
            <tr><th>col1</th><th>col2</th><th>col1</th><th>col2</th></tr>
            <tr><td>East</td><td>10</td><td>20</td><td>30</td><td>40</td></tr></table>"""
        names = [
            "Region",
            "Header A_col1",
            "Header A_col2",
            "Header B_col1",
            "Header B_col2",
        ]
        groups = preview_tables(html + html, 2, 3)
        self.assertEqual(groups[0]["headers"], names)
        self.assertEqual(
            groups[0]["source_rows"][2][1:5], ["col1", "col2", "col1", "col2"]
        )
        self.assertEqual(groups[1]["occurrence"], 2)
        table = select_table(
            html + html.replace(b"East", b"West"), ["header b_COL2"], 2, 2, 3
        )
        self.assertEqual(table.columns, names)
        self.assertEqual(table.rows, [["West", "10", "20", "30", "40"]])
        self.assertEqual(preview_tables(html, 3, 3), preview_tables(html, 3))
        self.assertEqual(preview_tables(html, 2, 8), [])

    def test_blank_rows_do_not_consume_data_and_distinct_repeated_labels_are_retained(
        self,
    ):
        from report_workbench.components.email_table import select_table

        html = b"""<table><tr><th>Qty</th><th rowspan="3">Region</th></tr>
            <tr><td></td></tr><tr><td>Qty</td></tr><tr><td>3</td><td>North</td></tr></table>"""
        table = select_table(html, ["Qty_Qty", "Region"], 1, None, 3)
        self.assertEqual(table.rows, [["3", "North"]])
        with self.assertRaisesRegex(ValueError, "[Dd]uplicate"):
            select_table(
                html.replace(b'rowspan="3"', b'rowspan="3" colspan="2"'),
                ["Region"],
                1,
                None,
                3,
            )

    def test_preview_excludes_ambiguous_headers_and_preserves_unicode(self):
        from report_workbench.components.email_table import preview_tables

        html = """<table><tr><th>Region</th><th>Qty</th><th>QTY</th><th></th></tr>
            <tr><td>Café</td><td>1</td><td>2</td><td>X</td></tr></table>"""
        (table,) = preview_tables(html.encode(), None)
        self.assertEqual(table["headers"], ["Region"])
        self.assertEqual(table["sample"], [["Café", "1", "2", "X"]])

    def test_nested_table_keeps_its_own_row_numbers_and_blank_labels(self):
        from report_workbench.components.email_table import preview_tables, select_table

        html = b"""<table><tr><td>Layout
            <table><tr><th></th><th>Sales</th></tr><tr></tr>
            <tr><td>Region</td><td>Target</td></tr>
            <tr><td>East</td><td>17</td></tr></table>
            </td></tr></table>"""
        (table,) = preview_tables(html, 1, 3)
        self.assertEqual(table["position"], 2)
        self.assertEqual(table["source_rows"][1], ["", ""])
        self.assertEqual(table["headers"], ["Region", "Sales_Target"])
        imported = select_table(html, ["Sales_Target"], 1, None, 3)
        self.assertEqual(imported.rows, [["East", "17"]])

    def test_matching_is_relative_to_required_headers_and_rejects_ambiguity(self):
        from report_workbench.components.email_table import select_table

        table = b"<table><tr><td>First name</td><td>QTY</td></tr><tr><td>East</td><td>3</td></tr></table>"
        html = (
            b"<table><tr><td>Layout</td></tr></table>"
            + table
            + table.replace(b"East", b"West")
        )
        with self.assertRaisesRegex(ValueError, "occurrence"):
            select_table(html, ["Qty"], None, None)
        self.assertEqual(
            select_table(html, [" first   NAME ", "qty"], None, 2).rows, [["West", "3"]]
        )
        for names, occurrence in [(["Missing"], None), (["qty"], 3)]:
            with self.assertRaises(ValueError):
                select_table(html, names, None, occurrence)
