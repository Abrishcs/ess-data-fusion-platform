"""Tests for src/harmonizer.py — Task 05 data harmonization.

Synthetic fixtures are used for technical tests.  A real CPI extraction is
copied into an isolated temporary processed root for the integration test; the
real data/processed, data/raw and registry are never modified.

Run from the project root:
    python src/test_harmonizer.py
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

_SRC_DIR = pathlib.Path(__file__).resolve().parent
_PROJECT_ROOT = _SRC_DIR.parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import harmonizer  # noqa: E402


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------

def _write_csv(path, rows):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        for row in rows:
            writer.writerow(row)


def _read_csv(path):
    with open(path, "r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _file_hash(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def _synthetic_cpi_config(mapping_version="1.2.3"):
    return {
        "name": "Synthetic CPI mapping",
        "version": "1.2.3",
        "mapping_version": mapping_version,
        "dataset": "CPI",
        "description": "Synthetic fixture for technical tests.",
        "unmatched_value_behavior": "blank",
        "cross_dataset_bridge": {"available": False, "note": "none"},
        "limitations": ["Synthetic fixture only."],
        "profiles": [
            {
                "id": "monthly_profile",
                "description": "Synthetic monthly table.",
                "source_schema": {
                    "columns": ["Month", "General inflation"],
                    "header_row_index": 0,
                    "exact_columns": True,
                },
                "target_schema": {
                    "columns": [
                        {"name": "period_label", "type": "period", "required": True},
                        {"name": "calendar", "type": "text", "required": True},
                        {
                            "name": "general_inflation",
                            "type": "number",
                            "required": True,
                            "unit": "percent",
                        },
                    ]
                },
                "period_rules": [
                    {
                        "id": "period_rule",
                        "rule": "PER-RULE",
                        "calendar": "Ethiopian",
                        "calendar_target": "calendar",
                        "explicit_values": [
                            {
                                "source": "March-EFY2016",
                                "target": "March EFY2016",
                                "rule": "PER-001",
                            }
                        ],
                    }
                ],
                "unit_rules": [
                    {
                        "id": "percent_asis",
                        "rule": "UNIT-PERCENT",
                        "source_unit": "percent",
                        "target_unit": "percent",
                        "factor": "1",
                    }
                ],
                "value_mappings": [],
                "column_mappings": [
                    {
                        "source": "Month",
                        "target": "period_label",
                        "transform": "period",
                        "period_rule": "period_rule",
                        "rule": "COL-MONTH",
                    },
                    {
                        "source": "General inflation",
                        "target": "general_inflation",
                        "transform": "number",
                        "unit_rule": "percent_asis",
                        "rule": "COL-GENERAL",
                    },
                ],
            },
            {
                "id": "items_profile",
                "description": "Synthetic item table.",
                "source_schema": {
                    "columns": ["Item", "Weight", "YoY", "Share"],
                    "header_row_index": 0,
                    "exact_columns": True,
                },
                "target_schema": {
                    "columns": [
                        {"name": "item_standard", "type": "category", "required": True},
                        {
                            "name": "weight_pct",
                            "type": "number",
                            "required": True,
                            "unit": "percent",
                        },
                        {
                            "name": "yoy_pct",
                            "type": "number",
                            "required": True,
                            "unit": "percent",
                        },
                        {
                            "name": "share_pct",
                            "type": "number",
                            "required": True,
                            "unit": "percent",
                        },
                    ]
                },
                "period_rules": [],
                "unit_rules": [
                    {
                        "id": "fraction_to_percent",
                        "rule": "UNIT-FRACTION",
                        "source_unit": "fraction",
                        "target_unit": "percent",
                        "factor": "100",
                    },
                    {
                        "id": "percent_asis",
                        "rule": "UNIT-PERCENT",
                        "source_unit": "percent",
                        "target_unit": "percent",
                        "factor": "1",
                    },
                ],
                "value_mappings": [
                    {
                        "target": "item_standard",
                        "classification": "Synthetic classification",
                        "rule": "VAL-GROUP",
                        "values": [
                            {
                                "source": "Bread",
                                "target": "Bread and Cereals",
                                "rule": "VAL-001",
                            },
                            {
                                "source": "Teff",
                                "target": "Teff",
                                "rule": "VAL-002",
                            },
                        ],
                    }
                ],
                "column_mappings": [
                    {
                        "source": "Item",
                        "target": "item_standard",
                        "transform": "category",
                        "rule": "COL-ITEM",
                    },
                    {
                        "source": "Weight",
                        "target": "weight_pct",
                        "transform": "number",
                        "unit_rule": "fraction_to_percent",
                        "rule": "COL-WEIGHT",
                    },
                    {
                        "source": "YoY",
                        "target": "yoy_pct",
                        "transform": "number",
                        "unit_rule": "percent_asis",
                        "rule": "COL-YOY",
                    },
                    {
                        "source": "Share",
                        "target": "share_pct",
                        "transform": "number",
                        "unit_rule": "percent_asis",
                        "rule": "COL-SHARE",
                    },
                ],
            },
        ],
    }


def _synthetic_agss_config():
    return {
        "name": "Synthetic AgSS mapping",
        "version": "1.0.0",
        "mapping_version": "1.0.0",
        "dataset": "AgSS",
        "description": "Synthetic AgSS fixture for separation tests.",
        "unmatched_value_behavior": "blank",
        "profiles": [
            {
                "id": "agss_profile",
                "description": "Synthetic AgSS table.",
                "source_schema": {
                    "columns": ["Crop", "Area"],
                    "header_row_index": 0,
                    "exact_columns": True,
                },
                "target_schema": {
                    "columns": [
                        {"name": "crop_label", "type": "text", "required": True},
                        {
                            "name": "area_hectares",
                            "type": "number",
                            "required": True,
                            "unit": "hectares",
                        },
                    ]
                },
                "period_rules": [],
                "unit_rules": [
                    {
                        "id": "hectares_asis",
                        "rule": "UNIT-HECTARE",
                        "source_unit": "hectares",
                        "target_unit": "hectares",
                        "factor": "1",
                    }
                ],
                "value_mappings": [],
                "column_mappings": [
                    {
                        "source": "Crop",
                        "target": "crop_label",
                        "transform": "copy",
                        "rule": "AGSS-COL-CROP",
                    },
                    {
                        "source": "Area",
                        "target": "area_hectares",
                        "transform": "number",
                        "unit_rule": "hectares_asis",
                        "rule": "AGSS-COL-AREA",
                    },
                ],
            }
        ],
    }


class HarmonizerTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = pathlib.Path(tempfile.mkdtemp(prefix="ess_harmonizer_test_"))
        self.root = self.temp / "processed"
        self.root.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.temp, ignore_errors=True)

    # -- fixture writers ---------------------------------------------------
    def make_document(
        self,
        document_id="CPI_test",
        dataset="CPI",
        tables=None,
        with_quality=True,
        warnings=None,
    ):
        tables = tables or [
            {
                "page": 1,
                "table": 1,
                "csv": "tables/page_0001_table_001.csv",
                "rows": [
                    ["MONTH", "General\nInflation"],
                    [" March-EFY2016 ", "4.0"],
                    ["April", "2.0"],
                ],
            },
            {
                "page": 1,
                "table": 2,
                "csv": "tables/page_0001_table_002.csv",
                "rows": [
                    ["Item", "Weight", "YoY", "Share"],
                    ["Bread", "0.25", "3.5", "0.1"],
                    ["Teff", "0.10", "1.0", "0.2"],
                    ["Mystery", "0.05", "2.0", "0.3"],
                ],
            },
        ]
        doc_dir = self.root / document_id
        doc_dir.mkdir(parents=True, exist_ok=True)
        table_metadata = []
        for index, table in enumerate(tables, start=1):
            csv_path = doc_dir / table["csv"]
            _write_csv(csv_path, table["rows"])
            table_metadata.append({
                "global_table_number": index,
                "page_number": table.get("page", index),
                "table_number": table.get("table", 1),
                "csv_file": table["csv"],
                "csv_path": "",
                "row_count": max(0, len(table["rows"]) - 1),
                "column_count": len(table["rows"][0]) if table["rows"] else 0,
                "data_row_count": max(0, len(table["rows"]) - 1),
                "warnings": table.get("warnings", []),
            })
        metadata = {
            "extractor_version": "1.0",
            "document": {
                "id": document_id,
                "filename": document_id + ".pdf",
                "dataset": dataset,
                "year": None,
                "period": None,
                "checksum": "synthetic",
                "disk_path": "",
                "size": 0,
                "source": "synthetic test",
                "source_url": "",
                "retrieved_at": "",
                "status": "registered",
            },
            "status": "completed",
            "tables": table_metadata,
            "warnings": list(warnings or []),
            "errors": [],
        }
        (doc_dir / "extraction_metadata.json").write_text(
            json.dumps(metadata, indent=2), encoding="utf-8"
        )
        if with_quality:
            quality_dir = doc_dir / "quality"
            quality_dir.mkdir(parents=True, exist_ok=True)
            (quality_dir / "quality_report.json").write_text(
                json.dumps({
                    "overall_status": "Needs Review",
                    "doc_id": document_id,
                    "dataset": dataset,
                }),
                encoding="utf-8",
            )
        return metadata["document"], doc_dir

    def run_synthetic(self, document_id="CPI_test", config=None, dataset="CPI"):
        doc_meta, doc_dir = self.make_document(document_id, dataset=dataset)
        config = config or _synthetic_cpi_config()
        report = harmonizer.harmonize_document(
            document_id,
            doc_meta,
            config=config,
            output_root=self.root,
        )
        return report, doc_meta, doc_dir

    # -- configuration validation -----------------------------------------
    def test_shipped_configs_validate_and_are_separate(self):
        cpi, cpi_errors, cpi_warnings = harmonizer.load_config("CPI")
        self.assertEqual(cpi_errors, [])
        self.assertIsNotNone(cpi)
        self.assertEqual(cpi["dataset"], "CPI")
        self.assertEqual(cpi["mapping_version"], "1.0.0")
        self.assertEqual(len(cpi["profiles"]), 4)
        self.assertFalse(cpi["cross_dataset_bridge"]["available"])
        self.assertEqual(cpi_warnings, [])

        agss, agss_errors, agss_warnings = harmonizer.load_config("AgSS")
        self.assertEqual(agss_errors, [])
        self.assertIsNotNone(agss)
        self.assertEqual(agss["dataset"], "AgSS")
        self.assertEqual(agss["profiles"], [])
        self.assertTrue(any("No table profiles" in item for item in agss_warnings))
        self.assertFalse(agss["cross_dataset_bridge"]["available"])

    def test_duplicate_target_columns_are_rejected(self):
        config = _synthetic_cpi_config()
        config["profiles"][0]["target_schema"]["columns"][1]["name"] = "period_label"
        validated, errors, warnings = harmonizer.validate_config(config)
        self.assertIsNone(validated)
        self.assertTrue(any("duplicate target column" in item for item in errors), errors)

    def test_ambiguous_column_and_value_mappings_are_rejected(self):
        config = _synthetic_cpi_config()
        config["profiles"][0]["target_schema"]["columns"].append(
            {"name": "unused_text", "type": "text", "required": False}
        )
        config["profiles"][0]["column_mappings"].append(
            {
                "source": "Month",
                "target": "unused_text",
                "transform": "copy",
                "rule": "COL-DUPLICATE",
            }
        )
        validated, errors, warnings = harmonizer.validate_config(config)
        self.assertIsNone(validated)
        self.assertTrue(any("more than once" in item for item in errors), errors)

        value_config = _synthetic_cpi_config()
        value_config["profiles"][1]["value_mappings"][0]["values"].append(
            {"source": "Bread", "target": "Duplicate", "rule": "VAL-DUP"}
        )
        validated, errors, warnings = harmonizer.validate_config(value_config)
        self.assertIsNone(validated)
        self.assertTrue(any("more than once" in item for item in errors), errors)

    def test_invalid_unit_factor_is_rejected(self):
        config = _synthetic_cpi_config()
        config["profiles"][1]["unit_rules"][0]["factor"] = "0"
        validated, errors, warnings = harmonizer.validate_config(config)
        self.assertIsNone(validated)
        self.assertTrue(any("invalid factor" in item for item in errors), errors)

    def test_missing_and_invalid_config(self):
        missing_path = self.temp / "missing.json"
        config, errors, warnings = harmonizer.load_config("CPI", missing_path)
        self.assertIsNone(config)
        self.assertTrue(any("No mapping configuration found" in item for item in errors), errors)

        invalid_path = self.temp / "invalid.json"
        invalid_path.write_text("{not valid json", encoding="utf-8")
        config, errors, warnings = harmonizer.load_config("CPI", invalid_path)
        self.assertIsNone(config)
        self.assertTrue(any("not valid JSON" in item for item in errors), errors)

        doc_meta, doc_dir = self.make_document("CPI_missing_config")
        report = harmonizer.harmonize_document(
            "CPI_missing_config",
            doc_meta,
            config_path=missing_path,
            output_root=self.root,
        )
        self.assertEqual(report["overall_status"], harmonizer.STATUS_NOT_HARMONIZED)
        self.assertTrue(report["errors"])
        self.assertTrue((doc_dir / "harmonized" / "harmonization_report.json").is_file())

    # -- mapping and preservation -----------------------------------------
    def test_valid_column_and_category_mapping(self):
        report, doc_meta, doc_dir = self.run_synthetic()
        self.assertEqual(report["overall_status"], harmonizer.STATUS_REVIEW)
        self.assertEqual(report["summary"]["tables_matched"], 2)
        self.assertEqual(report["summary"]["tables_harmonized"], 2)
        self.assertEqual(len(report["table_results"]), 2)

        table_files = sorted(
            (doc_dir / "harmonized" / "harmonized_tables").glob("*.csv")
        )
        self.assertEqual(len(table_files), 2)
        monthly = _read_csv(table_files[0])
        items = _read_csv(table_files[1])

        self.assertEqual(monthly[0]["period_label"], "March EFY2016")
        self.assertEqual(monthly[0]["calendar"], "Ethiopian")
        self.assertEqual(monthly[0]["general_inflation"], "4")
        self.assertEqual(monthly[1]["period_label"], "")
        self.assertEqual(
            monthly[1]["review_status"], "period_year_not_explicit"
        )
        self.assertEqual(monthly[1]["original::MONTH"], "April")

        # Original headers/values are retained beside standardized values.
        self.assertIn("original::MONTH", monthly[0])
        self.assertEqual(monthly[0]["original::MONTH"], " March-EFY2016 ")
        self.assertEqual(monthly[0]["original::General Inflation"], "4.0")

        self.assertEqual(items[0]["item_standard"], "Bread and Cereals")
        self.assertEqual(items[1]["item_standard"], "Teff")
        self.assertEqual(items[2]["item_standard"], "")
        self.assertEqual(items[2]["review_status"], "unmatched_value")
        self.assertEqual(items[0]["original::Item"], "Bread")

    def test_unit_conversion_and_original_values(self):
        report, doc_meta, doc_dir = self.run_synthetic()
        items_result = [
            result for result in report["table_results"]
            if result["profile_id"] == "items_profile"
        ][0]
        items = _read_csv(items_result["harmonized_csv"])
        self.assertEqual(items[0]["weight_pct"], "25")
        self.assertEqual(items[0]["weight_pct__unit"], "percent")
        self.assertEqual(items[1]["weight_pct"], "10")
        self.assertEqual(items[0]["original::Weight"], "0.25")
        self.assertEqual(items[2]["original::Weight"], "0.05")

        log = _read_csv(
            (doc_dir / "harmonized" / "mapping_log.csv")
        )
        conversion = [
            row for row in log
            if row["target_column"] == "weight_pct"
            and row["original_value"] == "0.25"
        ]
        self.assertTrue(conversion)
        self.assertEqual(conversion[0]["original_unit"], "fraction")
        self.assertEqual(conversion[0]["standardized_unit"], "percent")
        self.assertEqual(conversion[0]["unit_factor"], "100")
        self.assertEqual(conversion[0]["transformation_status"], "converted")

    def test_mapping_version_is_recorded_everywhere(self):
        report, doc_meta, doc_dir = self.run_synthetic()
        config = _synthetic_cpi_config(mapping_version="9.9.9")
        # The first run used 1.2.3; rerun with a changed version to prove the
        # version is read for every run, not cached.
        report = harmonizer.harmonize_document(
            "CPI_test",
            doc_meta,
            config=config,
            output_root=self.root,
        )
        self.assertEqual(report["mapping_config"]["mapping_version"], "9.9.9")
        log = _read_csv(doc_dir / "harmonized" / "mapping_log.csv")
        self.assertTrue(log)
        self.assertTrue(all(row["mapping_version"] == "9.9.9" for row in log))
        for table in report["table_results"]:
            rows = _read_csv(table["harmonized_csv"])
            self.assertTrue(rows)
            self.assertTrue(all(row["mapping_version"] == "9.9.9" for row in rows))

    def test_multiple_tables_and_repeated_runs(self):
        report, doc_meta, doc_dir = self.run_synthetic()
        self.assertEqual(report["summary"]["tables_matched"], 2)
        harmonized = doc_dir / "harmonized"
        stale = harmonized / "harmonized_tables" / "stale.csv"
        stale.write_text("stale", encoding="utf-8")
        first_log = (harmonized / "mapping_log.csv").read_text(encoding="utf-8")
        second = harmonizer.harmonize_document(
            "CPI_test",
            doc_meta,
            config=_synthetic_cpi_config(),
            output_root=self.root,
        )
        self.assertEqual(second["overall_status"], harmonizer.STATUS_REVIEW)
        self.assertFalse(stale.exists(), "repeated run must replace stale outputs")
        self.assertEqual(
            first_log,
            (harmonized / "mapping_log.csv").read_text(encoding="utf-8"),
        )
        self.assertEqual(
            len(list((harmonized / "harmonized_tables").glob("*.csv"))), 2
        )

    def test_ambiguous_profile_match_is_skipped_not_guessed(self):
        config = _synthetic_cpi_config()
        duplicate = json.loads(json.dumps(config["profiles"][0]))
        duplicate["id"] = "monthly_profile_2"
        for mapping in duplicate["column_mappings"]:
            mapping["rule"] = mapping["rule"] + "-2"
        config["profiles"] = [config["profiles"][0], duplicate]
        doc_meta, doc_dir = self.make_document(
            "CPI_ambiguous",
            tables=[{
                "page": 1,
                "table": 1,
                "csv": "tables/ambiguous.csv",
                "rows": [["MONTH", "General\nInflation"],
                         ["March-EFY2016", "4.0"]],
            }],
        )
        report = harmonizer.harmonize_document(
            "CPI_ambiguous",
            doc_meta,
            config=config,
            output_root=self.root,
        )
        self.assertEqual(report["overall_status"], harmonizer.STATUS_NOT_HARMONIZED)
        self.assertTrue(report["skipped_tables"])
        self.assertTrue(
            all(item["reason_code"] == "ambiguous_profile"
                for item in report["skipped_tables"])
        )

    # -- periods, unmatched values, missing inputs ------------------------
    def test_period_normalization_and_unmatched_period(self):
        report, doc_meta, doc_dir = self.run_synthetic()
        monthly_result = [
            result for result in report["table_results"]
            if result["profile_id"] == "monthly_profile"
        ][0]
        rows = _read_csv(monthly_result["harmonized_csv"])
        self.assertEqual(rows[0]["period_label"], "March EFY2016")
        self.assertEqual(rows[0]["calendar"], "Ethiopian")
        self.assertEqual(rows[1]["period_label"], "")
        self.assertEqual(rows[1]["calendar"], "")
        self.assertIn("year_not_explicit", rows[1]["review_status"])
        self.assertEqual(rows[1]["original::MONTH"], "April")

    def test_unmatched_values_are_blank_and_reviewed(self):
        report, doc_meta, doc_dir = self.run_synthetic()
        self.assertEqual(report["summary"]["unmatched_cells"], 2)
        self.assertTrue(report["unmatched_values"])
        reasons = {item["review_status"] for item in report["unmatched_values"]}
        self.assertIn("unmatched_value", reasons)
        self.assertIn("period_year_not_explicit", reasons)
        item_unmatched = [
            item for item in report["unmatched_values"]
            if item["original_value"] == "Mystery"
        ]
        self.assertTrue(item_unmatched)
        self.assertEqual(item_unmatched[0]["target_column"], "item_standard")

    def test_missing_extraction_outputs_still_write_a_report(self):
        report = harmonizer.harmonize_document(
            "CPI_no_extraction",
            {"id": "CPI_no_extraction", "dataset": "CPI", "filename": "none.pdf"},
            config=_synthetic_cpi_config(),
            output_root=self.root,
        )
        self.assertEqual(report["overall_status"], harmonizer.STATUS_NOT_HARMONIZED)
        self.assertTrue(any("Extraction output not found" in item for item in report["errors"]))
        output_dir = self.root / "CPI_no_extraction" / "harmonized"
        self.assertTrue((output_dir / "harmonization_report.json").is_file())
        self.assertTrue((output_dir / "mapping_log.csv").is_file())
        self.assertTrue((output_dir / "harmonization_summary.txt").is_file())
        self.assertTrue((output_dir / "harmonized_tables").is_dir())
        loaded, error = harmonizer.load_harmonization_report(
            "CPI_no_extraction", output_root=self.root
        )
        self.assertIsNone(error)
        self.assertIsNotNone(loaded)

    # -- dataset separation ------------------------------------------------
    def test_cpi_and_agss_are_processed_separately(self):
        cpi_meta, cpi_dir = self.make_document(
            "CPI_sep", dataset="CPI",
            tables=[{
                "page": 1, "table": 1,
                "csv": "tables/cpi.csv",
                "rows": [["MONTH", "General\nInflation"],
                         ["March-EFY2016", "4.0"]],
            }],
        )
        agss_meta, agss_dir = self.make_document(
            "AgSS_sep", dataset="AgSS",
            tables=[{
                "page": 1, "table": 1,
                "csv": "tables/agss.csv",
                "rows": [["Crop", "Area"], ["Wheat", "10"]],
            }],
        )
        cpi_report = harmonizer.harmonize_document(
            "CPI_sep", cpi_meta, config=_synthetic_cpi_config(),
            output_root=self.root,
        )
        agss_report = harmonizer.harmonize_document(
            "AgSS_sep", agss_meta, config=_synthetic_agss_config(),
            output_root=self.root,
        )
        self.assertEqual(cpi_report["dataset"], "CPI")
        self.assertEqual(agss_report["dataset"], "AgSS")
        self.assertEqual(cpi_report["table_results"][0]["profile_id"], "monthly_profile")
        self.assertEqual(agss_report["table_results"][0]["profile_id"], "agss_profile")
        cpi_rows = _read_csv(cpi_report["table_results"][0]["harmonized_csv"])
        agss_rows = _read_csv(agss_report["table_results"][0]["harmonized_csv"])
        self.assertTrue(all(row["dataset"] == "CPI" for row in cpi_rows))
        self.assertTrue(all(row["dataset"] == "AgSS" for row in agss_rows))
        self.assertNotIn("Wheat", json.dumps(cpi_rows))
        self.assertNotIn("March EFY2016", json.dumps(agss_rows))

        # A mismatched config must be rejected rather than joining datasets.
        mismatch = harmonizer.harmonize_document(
            "AgSS_sep", agss_meta, config=_synthetic_cpi_config(),
            output_root=self.root,
        )
        self.assertEqual(mismatch["overall_status"], harmonizer.STATUS_NOT_HARMONIZED)
        self.assertTrue(any("does not match" in item for item in mismatch["errors"]))

        # The shipped AgSS template has no verified profiles; it must leave
        # every table unmatched rather than inventing AgSS mappings.
        shipped, errors, warnings = harmonizer.load_config("AgSS")
        template_report = harmonizer.harmonize_document(
            "AgSS_sep", agss_meta, config=shipped,
            config_path=str(_PROJECT_ROOT / "config" / "harmonization" / "AgSS.json"),
            output_root=self.root,
        )
        self.assertEqual(template_report["overall_status"], harmonizer.STATUS_NOT_HARMONIZED)
        self.assertTrue(template_report["skipped_tables"])
        self.assertTrue(all(
            item["reason_code"] == "no_mapping_profile"
            for item in template_report["skipped_tables"]
        ))

    # -- reports -----------------------------------------------------------
    def test_report_and_output_generation(self):
        report, doc_meta, doc_dir = self.run_synthetic("CPI_report")
        output_dir = doc_dir / "harmonized"
        self.assertTrue((output_dir / "harmonized_tables").is_dir())
        self.assertTrue((output_dir / "harmonization_report.json").is_file())
        self.assertTrue((output_dir / "mapping_log.csv").is_file())
        self.assertTrue((output_dir / "harmonization_summary.txt").is_file())
        self.assertEqual(report["schema_version"], harmonizer.REPORT_SCHEMA_VERSION)
        self.assertEqual(report["harmonizer_version"], harmonizer.HARMONIZER_VERSION)
        self.assertEqual(report["doc_id"], "CPI_report")
        self.assertEqual(report["filename"], "CPI_report.pdf")
        self.assertEqual(report["dataset"], "CPI")
        self.assertEqual(report["mapping_config"]["mapping_version"], "1.2.3")
        self.assertTrue(report["quality_assessment"]["available"])
        self.assertEqual(report["quality_assessment"]["overall_status"], "Needs Review")
        self.assertTrue(report["limitations"])
        self.assertTrue(report["table_results"])
        self.assertIn("mapping_log_rows", report["summary"])
        self.assertIn("Harmonized", output_dir.joinpath("harmonization_summary.txt").read_text(encoding="utf-8"))
        loaded, error = harmonizer.load_harmonization_report(
            "CPI_report", output_root=self.root
        )
        self.assertIsNone(error)
        self.assertEqual(loaded["doc_id"], "CPI_report")

    def test_real_cpi_extraction_is_harmonized_read_only(self):
        real = _PROJECT_ROOT / "data" / "processed" / "CPI_3c38829f163b"
        if not (real / "extraction_metadata.json").is_file():
            self.skipTest("Real CPI extraction output is not available")
        destination = self.root / real.name
        shutil.copytree(real, destination)
        metadata_path = destination / "extraction_metadata.json"
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        for table in metadata.get("tables", []):
            table["csv_path"] = str(destination / table.get("csv_file", ""))
        metadata_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")

        before = {}
        for path in sorted((destination / "tables").glob("*.csv")):
            before[path.name] = _file_hash(path)

        config, errors, warnings = harmonizer.load_config("CPI")
        self.assertEqual(errors, [])
        report = harmonizer.harmonize_document(
            real.name,
            metadata["document"],
            config=config,
            config_path=str(_PROJECT_ROOT / "config" / "harmonization" / "CPI.json"),
            output_root=self.root,
        )
        self.assertEqual(report["overall_status"], harmonizer.STATUS_REVIEW)
        self.assertEqual(report["summary"]["tables_matched"], 4)
        self.assertEqual(report["summary"]["tables_skipped"], 12)
        profiles = {result["profile_id"] for result in report["table_results"]}
        self.assertEqual(
            profiles,
            {
                "cpi_month_to_month",
                "cpi_12m_overall",
                "cpi_12m_food_nonfood",
                "cpi_item_inflation",
            },
        )
        for result in report["table_results"]:
            self.assertTrue(pathlib.Path(result["harmonized_csv"]).is_file())
            rows = _read_csv(result["harmonized_csv"])
            self.assertTrue(rows)
            self.assertTrue(all(row["mapping_version"] == "1.0.0" for row in rows))
            self.assertTrue(any(key.startswith("original::") for key in rows[0]))

        log = _read_csv(destination / "harmonized" / "mapping_log.csv")
        self.assertTrue(log)
        self.assertTrue(all(row["mapping_version"] == "1.0.0" for row in log))
        self.assertTrue(any(row["original_value"] == "read and Cereals" for row in log))

        after = {}
        for path in sorted((destination / "tables").glob("*.csv")):
            after[path.name] = _file_hash(path)
        self.assertEqual(before, after, "extraction CSVs must not be modified")


if __name__ == "__main__":
    unittest.main(verbosity=2)
