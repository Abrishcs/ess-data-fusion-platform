"""Tests for src/agss_normalizer.py.

The real-PDF integration test is skipped when no AgSS PDF is available under
data/raw/AgSS/.  It writes only to a temporary processed-output root and never
modifies the real data/processed files.

Run from the project root:
    python src/test_agss_normalizer.py
"""

from __future__ import annotations

import csv
import hashlib
import json
import pathlib
import shutil
import sys
import tempfile
import unittest

_SRC_DIR = pathlib.Path(__file__).parent.resolve()
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import agss_normalizer as normalizer


def _real_agss_pdf():
    candidates = sorted(
        pathlib.Path("data").joinpath("raw", "AgSS").glob("*.pdf")
    )
    return candidates[0] if candidates else None


def _snapshot_files(root):
    snapshot = {}
    if not root.exists():
        return snapshot
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if "normalized" in path.relative_to(root).parts:
            continue
        snapshot[path.relative_to(root).as_posix()] = hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
    return snapshot


class HelperTests(unittest.TestCase):
    def test_clean_label_removes_dot_leaders_and_ellipsis(self):
        cases = {
            "Grain Crops. . . . . .. \u2026": "Grain Crops",
            "Cereals..........................": "Cereals",
            "White haricot beans..... .": "White haricot beans",
            "Mung bean /\"Masho\"\u2026.": 'Mung bean /"Masho"',
            "Oats/'Aja'": "Oats/'Aja'",
            "People\u2019s Zone": "People\u2019s Zone",
        }
        for raw, expected in cases.items():
            self.assertEqual(normalizer._clean_label(raw), expected)

    def test_clean_text_removes_private_use_glyphs(self):
        self.assertEqual(normalizer._clean_text("A\ue000B"), "AB")
        self.assertEqual(normalizer._clean_text("A\ufffdB"), "AB")

    def test_group_lines_orders_by_vertical_position(self):
        words = [
            {"text": "second", "top": 120.1, "x0": 20.0, "x1": 50.0},
            {"text": "first", "top": 100.0, "x0": 10.0, "x1": 40.0},
            {"text": "same-line", "top": 100.2, "x0": 50.0, "x1": 90.0},
        ]
        lines = normalizer._group_lines(words)
        self.assertEqual(len(lines), 2)
        self.assertEqual([w["text"] for w in lines[0]["words"]], ["first", "same-line"])
        self.assertEqual([w["text"] for w in lines[1]["words"]], ["second"])

    def test_classify_core_4_column_page(self):
        text = """
        Table 6 - Area, Production and Yield of Crops for Private Peasant Holdings
        for 2021/22 (2014 E.C) Meher Season
        Afar Region
        Number of Area in Production in
        Crop Yield (Qt/Hac)
        Holders Hectares Quintals
        Grain Crops 10,958.00 9,943.00 49,332.50
        """
        self.assertEqual(
            normalizer.classify_page_text(text),
            normalizer.KIND_CORE_4COL,
        )

    def test_classify_core_6_column_page(self):
        text = """
        Estimate of Holders, Area, Production, Standard Errors and Coefficient of Variations
        For Crops 2021/22 (2014 E.C.)
        Ethiopia
        Standard CV Standard CV
        Crop Area Production
        Error (%) Error (%)
        Grain Crops 12,196,548.67 235,354.67 1.93 327,903,521.41 7,337,161.99 2.24
        """
        self.assertEqual(
            normalizer.classify_page_text(text),
            normalizer.KIND_CORE_6COL,
        )

    def test_classify_summary_table(self):
        text = """
        Table 4: Area, Production and Yield of Crops For Private Peasant Holdings
        For Meher Season 2021/22 (2014 E.C)
        Ethiopia
        Number Area % Production % Yield
        Crop
        of Holders (in Hac) Distribution (In Qts) Distribution (Qt/Hac)
        Grain Crops 16,786,933.00 12,196,548.67 100.00 327,903,521.41 100.00
        """
        self.assertEqual(
            normalizer.classify_page_text(text),
            normalizer.KIND_SUMMARY,
        )

    def test_classify_appendix_and_form(self):
        self.assertEqual(
            normalizer.classify_page_text(
                "APPENDIX III - Number of EAs and Households Planned and Covered"
            ),
            normalizer.KIND_APPENDIX,
        )
        self.assertEqual(
            normalizer.classify_page_text("Form Ag.S.S. 2014/0"),
            normalizer.KIND_APPENDIX,
        )

    def test_classify_front_matter_and_narrative_as_other(self):
        self.assertEqual(
            normalizer.classify_page_text("List of Tables\nTable 2 - Area, Production and Yield"),
            normalizer.KIND_OTHER,
        )
        self.assertEqual(
            normalizer.classify_page_text(
                "The crop yield and production of peasant holders increased this year."
            ),
            normalizer.KIND_OTHER,
        )

    def test_read_normalized_table_missing_file(self):
        self.assertEqual(
            normalizer.read_normalized_table("does-not-exist.csv"),
            [],
        )

    def test_invalid_document_inputs_fail_cleanly(self):
        with self.assertRaises(ValueError):
            normalizer.normalize_document({
                "id": "AgSS_test",
                "dataset": "CPI",
                "disk_path": "missing.pdf",
            })
        with self.assertRaises(ValueError):
            normalizer.normalize_document({
                "id": "../bad",
                "dataset": "AgSS",
                "disk_path": "missing.pdf",
            })
        with self.assertRaises(FileNotFoundError):
            normalizer.normalize_document({
                "id": "AgSS_test",
                "dataset": "AgSS",
                "disk_path": "missing.pdf",
            })


class RealAgssIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pdf_path = _real_agss_pdf()
        if cls.pdf_path is None:
            raise unittest.SkipTest("No AgSS PDF found under data/raw/AgSS/")

        cls.temp_root = pathlib.Path(
            tempfile.mkdtemp(prefix="ess_agss_normalizer_test_")
        )
        cls.doc_id = "AgSS_normalizer_fixture"
        cls.doc_dir = cls.temp_root / cls.doc_id
        (cls.doc_dir / "quality").mkdir(parents=True, exist_ok=True)
        (cls.doc_dir / "tables").mkdir(parents=True, exist_ok=True)

        (cls.doc_dir / "extraction_metadata.json").write_text(
            json.dumps({
                "status": "completed_with_warnings",
                "document": {"dataset": "AgSS"},
            }),
            encoding="utf-8",
        )
        (cls.doc_dir / "quality" / "quality_report.json").write_text(
            json.dumps({
                "overall_status": "Poor",
                "assessed_at": "2026-11-19T00:00:00+00:00",
                "quality_indicators": {
                    "completeness_pct": 15.2,
                    "total_issue_count": 3122,
                },
            }),
            encoding="utf-8",
        )
        (cls.doc_dir / "tables" / "raw_sentinel.csv").write_text(
            "raw,do-not-change\n1,yes\n",
            encoding="utf-8",
        )
        cls.raw_snapshot = _snapshot_files(cls.doc_dir)

        cls.doc = {
            "id": cls.doc_id,
            "dataset": "AgSS",
            "filename": cls.pdf_path.name,
            "name": cls.pdf_path.name,
            "year": 2014,
            "period": "Meher",
            "disk_path": str(cls.pdf_path.resolve()),
        }
        cls.report = normalizer.normalize_document(
            cls.doc, output_root=cls.temp_root
        )
        cls.normalized_dir = cls.doc_dir / "normalized"

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "temp_root"):
            shutil.rmtree(cls.temp_root, ignore_errors=True)

    def _table_for_page(self, page_number):
        for table in self.report["tables"]:
            if table["page_number"] == page_number:
                return table
        self.fail("No normalized table found for page " + str(page_number))

    def test_summary_counts_and_completeness(self):
        summary = self.report["summary"]
        self.assertEqual(self.report["status"], "completed")
        self.assertEqual(summary["core_tables_detected"], 97)
        self.assertEqual(summary["core_tables_normalized"], 97)
        self.assertEqual(summary["core_tables_failed"], 0)
        self.assertEqual(summary["pages_by_kind"][normalizer.KIND_CORE_4COL], 86)
        self.assertEqual(summary["pages_by_kind"][normalizer.KIND_CORE_6COL], 11)
        self.assertEqual(summary["core_value_cells"], 24600)
        self.assertGreater(summary["core_rows"], 5000)
        self.assertGreater(summary["core_missing_cells"], 0)
        self.assertGreaterEqual(summary["core_completeness_pct"], 90.0)
        self.assertLessEqual(summary["core_completeness_pct"], 100.0)

    def test_page_24_core_values_and_region(self):
        table = self._table_for_page(24)
        self.assertEqual(table["kind"], normalizer.KIND_CORE_4COL)
        self.assertEqual(table["region"], "Afar Region")
        self.assertEqual(table["row_count"], 60)
        self.assertEqual(table["value_column_count"], 4)
        rows = normalizer.read_normalized_table(table["csv_path"])
        by_crop = {row["Crop"]: row for row in rows}
        self.assertIn("Grain Crops", by_crop)
        maize = by_crop["Maize"]
        self.assertEqual(maize["Number of Holders"], "6,325.00")
        self.assertEqual(maize["Area in Hectares"], "4,651.00")
        self.assertEqual(maize["Production in Quintals"], "36,041.69")
        self.assertEqual(maize["Yield (Qt/Hac)"], "7.75")

    def test_page_115_six_column_values(self):
        table = self._table_for_page(115)
        self.assertEqual(table["kind"], normalizer.KIND_CORE_6COL)
        self.assertEqual(table["region"], "Ethiopia")
        self.assertEqual(table["value_column_count"], 6)
        rows = normalizer.read_normalized_table(table["csv_path"])
        by_crop = {row["Crop"]: row for row in rows}
        maize = by_crop["Maize"]
        self.assertEqual(maize["Area"], "2,563,201.21")
        self.assertEqual(maize["Area Standard Error"], "89,178.93")
        self.assertEqual(maize["Area CV (%)"], "3.48")
        self.assertEqual(maize["Production"], "107,513,689.44")
        self.assertEqual(maize["Production Standard Error"], "4,584,002.03")
        self.assertEqual(maize["Production CV (%)"], "4.26")

    def test_raw_extraction_is_untouched(self):
        after = _snapshot_files(self.doc_dir)
        self.assertEqual(after, self.raw_snapshot)
        self.assertTrue(self.normalized_dir.is_dir())
        self.assertTrue(
            (self.doc_dir / "extraction_metadata.json").is_file()
        )
        self.assertTrue(
            (self.doc_dir / "quality" / "quality_report.json").is_file()
        )

    def test_report_and_summary_outputs_exist(self):
        outputs = self.report["outputs"]
        for key in (
            "report_json",
            "tables_index_csv",
            "summary_txt",
            "normalized_dir",
            "tables_dir",
        ):
            self.assertTrue(
                pathlib.Path(outputs[key]).exists(),
                "Missing output: " + key,
            )
        summary_text = pathlib.Path(outputs["summary_txt"]).read_text(
            encoding="utf-8"
        )
        self.assertIn("Raw extraction: untouched", summary_text)
        self.assertIn("15.2%", summary_text)
        self.assertIn("not the official quality status", summary_text)
        self.assertIn("Core completeness:", summary_text)

    def test_raw_quality_is_referenced_not_replaced(self):
        raw = self.report["raw_quality_reference"]
        self.assertTrue(raw["available"])
        self.assertEqual(raw["overall_status"], "Poor")
        self.assertEqual(raw["completeness_pct"], 15.2)
        self.assertEqual(raw["total_issue_count"], 3122)
        self.assertIn("not modified", raw["note"])

    def test_load_report_round_trip(self):
        loaded, error = normalizer.load_normalization_report(
            self.doc_id, output_root=self.temp_root
        )
        self.assertIsNone(error)
        self.assertIsNotNone(loaded)
        self.assertEqual(
            loaded["summary"]["core_tables_normalized"],
            self.report["summary"]["core_tables_normalized"],
        )

    def test_index_csv_lists_every_normalized_table(self):
        path = pathlib.Path(self.report["outputs"]["tables_index_csv"])
        with open(str(path), "r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 97)
        self.assertEqual(
            sum(1 for row in rows if row["kind"] == normalizer.KIND_CORE_4COL),
            86,
        )
        self.assertEqual(
            sum(1 for row in rows if row["kind"] == normalizer.KIND_CORE_6COL),
            11,
        )

    def test_summary_and_appendix_pages_not_forced_into_core_schema(self):
        by_page = {
            page["page_number"]: page
            for page in self.report["not_normalized_pages"]
        }
        self.assertEqual(by_page[23]["kind"], normalizer.KIND_SUMMARY)
        self.assertEqual(by_page[126]["kind"], normalizer.KIND_APPENDIX)
        self.assertEqual(by_page[129]["kind"], normalizer.KIND_APPENDIX)
        self.assertEqual(by_page[4]["kind"], normalizer.KIND_OTHER)
        core_pages = {
            table["page_number"] for table in self.report["tables"]
        }
        self.assertNotIn(23, core_pages)
        self.assertNotIn(126, core_pages)
        self.assertNotIn(129, core_pages)


if __name__ == "__main__":
    unittest.main(verbosity=2)
