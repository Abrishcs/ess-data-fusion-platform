"""Tests for src/fusion.py - Task 06 statistically safe fusion.

All produced datasets in these tests are synthetic technical fixtures.  They
are not ESS statistical observations.  Fixtures live in isolated temporary
roots; real data/processed, data/raw, data/fused and the registry are untouched.

Run from the project root:
    python src/test_fusion.py
"""

from __future__ import annotations

import copy
import json
import pathlib
import sys
import unittest

_SRC_DIR = pathlib.Path(__file__).resolve().parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import fusion  # noqa: E402
import fusion_test_fixtures as fixtures  # noqa: E402
import validator  # noqa: E402


def default_rows(start=1, count=2, value_start=10):
    rows = []
    for index in range(count):
        rows.append({
            "period_label": "2020-" + str(start + index).zfill(2),
            "calendar": "Gregorian",
            "value": str(value_start + index),
            "value__unit": "percent",
        })
    return rows


class FusionTests(unittest.TestCase):
    def setUp(self):
        self.env = fixtures.SyntheticEnvironment()

    def tearDown(self):
        self.env.close()

    def pair(self, left_rows=None, right_rows=None, left_kwargs=None,
             right_kwargs=None, config_kwargs=None):
        left_kwargs = dict(left_kwargs or {})
        right_kwargs = dict(right_kwargs or {})
        left = self.env.add_document(
            fixtures.synthetic_doc("CPI", 1),
            rows=left_rows if left_rows is not None else default_rows(),
            table_profile="left_profile",
            **left_kwargs,
        )
        right = self.env.add_document(
            fixtures.synthetic_doc("CPI", 2),
            rows=right_rows if right_rows is not None else default_rows(value_start=20),
            table_profile="right_profile",
            **right_kwargs,
        )
        config = fixtures.join_config(
            left,
            right,
            left_profile="left_profile",
            right_profile="right_profile",
            **(config_kwargs or {}),
        )
        return left, right, config

    def run_fusion(self, config):
        return fusion.fuse(
            config,
            self.env.documents,
            processed_root=self.env.processed,
            fused_root=self.env.fused,
        )

    def dataset_rows(self, fusion_id):
        path = self.env.fused / fusion_id / "fused_dataset.csv"
        with path.open("r", encoding="utf-8", newline="") as handle:
            import csv
            return list(csv.DictReader(handle))

    # ------------------------------------------------------------------
    # Basic output and repeatability
    # ------------------------------------------------------------------
    def test_successful_join_writes_all_required_outputs(self):
        _, _, config = self.pair()
        report = self.run_fusion(config)
        self.assertEqual(report["status"], fusion.STATUS_FUSED)
        self.assertEqual(report["summary"]["output_rows"], 2)
        self.assertEqual(report["summary"]["lineage_rows"], 4)
        target = self.env.fused / config["fusion_id"]
        self.assertTrue(target.is_dir())
        for name in (
            "fused_dataset.csv",
            "fusion_report.json",
            "validation_report.json",
            "source_lineage.csv",
            "fusion_summary.txt",
        ):
            self.assertTrue((target / name).is_file(), name)
        rows = self.dataset_rows(config["fusion_id"])
        self.assertEqual([row["period_label"] for row in rows], ["2020-01", "2020-02"])
        self.assertEqual(rows[0]["left_value"], "10")
        self.assertEqual(rows[0]["right_value"], "20")
        self.assertIn("left__document_id", rows[0])

    def test_source_files_are_not_modified_by_fusion(self):
        left, right, config = self.pair()
        before = {
            left["id"]: pathlib.Path(
                self.env.processed / left["id"] / "harmonized" / "harmonized_tables" / "table_001.csv"
            ).read_bytes(),
            right["id"]: pathlib.Path(
                self.env.processed / right["id"] / "harmonized" / "harmonized_tables" / "table_001.csv"
            ).read_bytes(),
        }
        self.assertEqual(self.run_fusion(config)["status"], fusion.STATUS_FUSED)
        for doc_id, payload in before.items():
            after = pathlib.Path(
                self.env.processed / doc_id / "harmonized" / "harmonized_tables" / "table_001.csv"
            ).read_bytes()
            self.assertEqual(payload, after)

    def test_fusion_is_repeatable_for_same_inputs(self):
        _, _, config = self.pair()
        first = self.run_fusion(config)
        second = self.run_fusion(config)
        self.assertEqual(first["status"], fusion.STATUS_FUSED)
        self.assertEqual(second["status"], fusion.STATUS_FUSED)
        self.assertEqual(first["output_sha256"], second["output_sha256"])
        self.assertEqual(first["source_hashes"], second["source_hashes"])
        self.assertEqual(
            first["repeatable_inputs"]["config_sha256"],
            second["repeatable_inputs"]["config_sha256"],
        )

    def test_rejected_fusion_writes_no_dataset(self):
        left_rows = default_rows() + [copy.deepcopy(default_rows()[0])]
        right_rows = default_rows(value_start=20) + [copy.deepcopy(default_rows(value_start=20)[0])]
        _, _, config = self.pair(
            left_rows=left_rows,
            right_rows=right_rows,
            config_kwargs={
                "cardinality": "many_to_many",
                "allow_many": True,
                "many_justification": "Synthetic technical test only.",
            },
        )
        report = self.run_fusion(config)
        self.assertEqual(report["status"], fusion.STATUS_REJECTED)
        self.assertEqual(report["outputs"], {})
        self.assertFalse((self.env.fused / config["fusion_id"]).exists())
        self.assertTrue(report["errors"])

    def test_missing_prerequisites_are_rejected_without_output(self):
        _, _, config = self.pair(
            left_kwargs={"omit_extraction": True, "omit_quality": True}
        )
        report = self.run_fusion(config)
        self.assertEqual(report["status"], fusion.STATUS_REJECTED)
        self.assertFalse((self.env.fused / config["fusion_id"]).exists())
        self.assertTrue(any("no extraction output" in item for item in report["errors"]))

    def test_invalid_fusion_id_is_rejected(self):
        _, _, config = self.pair()
        config["fusion_id"] = "../escape"
        report = self.run_fusion(config)
        self.assertEqual(report["status"], fusion.STATUS_REJECTED)
        self.assertFalse(any(self.env.fused.iterdir()))
        self.assertTrue(any("fusion_id" in item for item in report["errors"]))

    def test_max_output_rows_prevents_unexpected_large_output(self):
        _, _, config = self.pair(config_kwargs={"max_output_rows": 1})
        report = self.run_fusion(config)
        self.assertEqual(report["status"], fusion.STATUS_REJECTED)
        self.assertTrue(any("max_output_rows" in item for item in report["errors"]))
        self.assertFalse((self.env.fused / config["fusion_id"]).exists())

    # ------------------------------------------------------------------
    # Join types and unmatched records
    # ------------------------------------------------------------------
    def test_left_join_keeps_unmatched_left_rows_when_allowed(self):
        right_rows = [
            {"period_label": "2020-01", "calendar": "Gregorian", "value": "20", "value__unit": "percent"},
            {"period_label": "2020-03", "calendar": "Gregorian", "value": "22", "value__unit": "percent"},
        ]
        _, _, config = self.pair(
            right_rows=right_rows,
            config_kwargs={"join_type": "left", "allow_unmatched": True},
        )
        report = self.run_fusion(config)
        self.assertEqual(report["status"], fusion.STATUS_FUSED)
        rows = self.dataset_rows(config["fusion_id"])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["period_label"], "2020-02")
        self.assertEqual(rows[1]["right_value"], "")
        lineage = (self.env.fused / config["fusion_id"] / "source_lineage.csv").read_text(encoding="utf-8")
        self.assertIn("left_unmatched", lineage)
        self.assertEqual(report["summary"]["unmatched_left"], 1)
        self.assertEqual(report["summary"]["unmatched_right"], 1)

    def test_right_join_keeps_unmatched_right_rows_when_allowed(self):
        right_rows = [
            {"period_label": "2020-01", "calendar": "Gregorian", "value": "20", "value__unit": "percent"},
            {"period_label": "2020-03", "calendar": "Gregorian", "value": "22", "value__unit": "percent"},
        ]
        _, _, config = self.pair(
            right_rows=right_rows,
            config_kwargs={"join_type": "right", "allow_unmatched": True},
        )
        report = self.run_fusion(config)
        self.assertEqual(report["status"], fusion.STATUS_FUSED)
        rows = self.dataset_rows(config["fusion_id"])
        self.assertEqual(len(rows), 2)
        self.assertTrue(any("period=2020-03" in row["join_key_values"] for row in rows))
        right_only = [
            row for row in rows if row["left__document_id"] == ""
        ]
        self.assertEqual(len(right_only), 1)
        self.assertTrue(right_only[0]["right__document_id"])
        self.assertIn("right_unmatched", (
            self.env.fused / config["fusion_id"] / "source_lineage.csv"
        ).read_text(encoding="utf-8"))

    def test_outer_join_keeps_unmatched_rows_from_both_sides(self):
        right_rows = [
            {"period_label": "2020-01", "calendar": "Gregorian", "value": "20", "value__unit": "percent"},
            {"period_label": "2020-03", "calendar": "Gregorian", "value": "22", "value__unit": "percent"},
        ]
        _, _, config = self.pair(
            right_rows=right_rows,
            config_kwargs={"join_type": "outer", "allow_unmatched": True},
        )
        report = self.run_fusion(config)
        self.assertEqual(report["status"], fusion.STATUS_FUSED)
        rows = self.dataset_rows(config["fusion_id"])
        self.assertEqual(len(rows), 3)
        self.assertEqual(
            [row["period_label"] for row in rows],
            ["2020-01", "2020-02", ""],
        )
        self.assertTrue(any("period=2020-03" in row["join_key_values"] for row in rows))

    def test_one_to_many_fusion_outputs_all_matching_rows(self):
        right_rows = [
            {"period_label": "2020-01", "calendar": "Gregorian", "value": "20", "value__unit": "percent"},
            {"period_label": "2020-01", "calendar": "Gregorian", "value": "21", "value__unit": "percent"},
            {"period_label": "2020-02", "calendar": "Gregorian", "value": "22", "value__unit": "percent"},
        ]
        _, _, config = self.pair(
            right_rows=right_rows,
            config_kwargs={"cardinality": "one_to_many"},
        )
        report = self.run_fusion(config)
        self.assertEqual(report["status"], fusion.STATUS_FUSED)
        self.assertEqual(report["summary"]["output_rows"], 3)
        self.assertEqual(len(self.dataset_rows(config["fusion_id"])), 3)

    def test_many_to_many_rejected_without_output(self):
        left_rows = default_rows() + [copy.deepcopy(default_rows()[0])]
        right_rows = default_rows(value_start=20) + [copy.deepcopy(default_rows(value_start=20)[0])]
        _, _, config = self.pair(
            left_rows=left_rows,
            right_rows=right_rows,
            config_kwargs={"cardinality": "many_to_many"},
        )
        report = self.run_fusion(config)
        self.assertEqual(report["status"], fusion.STATUS_REJECTED)
        self.assertFalse((self.env.fused / config["fusion_id"]).exists())

    # ------------------------------------------------------------------
    # Append
    # ------------------------------------------------------------------
    def test_compatible_append_writes_unified_output(self):
        left = self.env.add_document(
            fixtures.synthetic_doc("CPI", 1),
            rows=default_rows(),
            table_profile="synthetic_profile_1",
        )
        right = self.env.add_document(
            fixtures.synthetic_doc("CPI", 2),
            rows=default_rows(start=3, value_start=20),
            table_profile="synthetic_profile_2",
        )
        config = fixtures.append_config([left, right])
        report = self.run_fusion(config)
        self.assertEqual(report["status"], fusion.STATUS_FUSED)
        self.assertEqual(report["summary"]["output_rows"], 4)
        rows = self.dataset_rows(config["fusion_id"])
        self.assertEqual(len(rows), 4)
        self.assertEqual({row["source_id"] for row in rows}, {"source_1", "source_2"})
        self.assertTrue(all(row["relationship"] == "appended" for row in rows))
        lineage = (self.env.fused / config["fusion_id"] / "source_lineage.csv").read_text(encoding="utf-8")
        self.assertEqual(lineage.count("appended"), 4)

    def test_append_missing_source_column_is_rejected(self):
        left = self.env.add_document(
            fixtures.synthetic_doc("CPI", 1),
            rows=default_rows(),
            data_fields=["period_label", "calendar", "value", "value__unit"],
            table_profile="synthetic_profile_1",
        )
        right = self.env.add_document(
            fixtures.synthetic_doc("CPI", 2),
            rows=default_rows(start=3, value_start=20),
            data_fields=["period_label", "calendar", "value", "value__unit"],
            table_profile="synthetic_profile_2",
        )
        config = fixtures.append_config([left, right])
        config["sources"][1]["required_columns"].append("missing_append_column")
        report = self.run_fusion(config)
        self.assertEqual(report["status"], fusion.STATUS_REJECTED)
        self.assertFalse((self.env.fused / config["fusion_id"]).exists())

    # ------------------------------------------------------------------
    # CPI / AgSS incompatibility
    # ------------------------------------------------------------------
    def test_cpi_agss_fusion_is_rejected_without_documented_bridge(self):
        left = fixtures.synthetic_doc("CPI", 1, "synthetic_cpi.pdf")
        right = fixtures.synthetic_doc("AgSS", 2, "synthetic_agss.pdf")
        config = fixtures.join_config(
            left, right, left_profile="left_profile", right_profile="right_profile"
        )
        report = self.run_fusion(config)
        self.assertEqual(report["status"], fusion.STATUS_REJECTED)
        self.assertFalse((self.env.fused / config["fusion_id"]).exists())
        joined = "\n".join(report["errors"])
        self.assertIn("Cross-dataset fusion is rejected", joined)
        self.assertIn("CPI and AgSS", joined)

    # ------------------------------------------------------------------
    # Config discovery and report loading
    # ------------------------------------------------------------------
    def test_config_discovery_and_load(self):
        _, _, config = self.pair()
        path = self.env.config_dir / "synthetic_valid.json"
        fixtures.write_json(path, config)
        discovered = fusion.discover_configs(config_dir=self.env.config_dir)
        self.assertEqual(len(discovered), 1)
        self.assertEqual(discovered[0]["fusion_id"], config["fusion_id"])
        loaded, errors, warnings = fusion.load_config(path)
        self.assertFalse(errors)
        self.assertEqual(loaded["fusion_id"], config["fusion_id"])

    def test_invalid_json_config_is_reported(self):
        path = self.env.config_dir / "broken.json"
        path.write_text("{not valid json", encoding="utf-8")
        loaded, errors, warnings = fusion.load_config(path)
        self.assertIsNone(loaded)
        self.assertTrue(any("not valid JSON" in item for item in errors))

    def test_saved_fusion_report_and_listing(self):
        _, _, config = self.pair()
        report = self.run_fusion(config)
        loaded, error = fusion.load_fusion_report(
            config["fusion_id"], output_root=self.env.fused
        )
        self.assertIsNone(error)
        self.assertEqual(loaded["status"], fusion.STATUS_FUSED)
        reports = fusion.list_fusion_reports(output_root=self.env.fused)
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0]["fusion_id"], config["fusion_id"])
        self.assertIsNone(reports[0]["error"])

    def test_report_contains_validation_lineage_and_provenance(self):
        _, _, config = self.pair()
        report = self.run_fusion(config)
        self.assertEqual(report["validation_summary"]["overall_status"], validator.STATUS_VALID)
        self.assertEqual(len(report["source_hashes"]), 2)
        self.assertTrue(report["output_sha256"])
        self.assertTrue(report["repeatable_inputs"]["config_sha256"])
        validation_path = self.env.fused / config["fusion_id"] / "validation_report.json"
        payload = json.loads(validation_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["overall_status"], validator.STATUS_VALID)
        lineage = (self.env.fused / config["fusion_id"] / "source_lineage.csv").read_text(encoding="utf-8")
        self.assertIn("SYNTH_CPI_01", lineage)
        self.assertIn("SYNTH_CPI_02", lineage)
        self.assertIn("mapping_version", lineage)


    # ------------------------------------------------------------------
    # Edge case D3: three-source append
    # ------------------------------------------------------------------
    def test_three_source_append_combines_all_rows(self):
        """Append fusion with three sources produces rows from all three."""
        docs = []
        for idx in range(1, 4):
            # Let fixture auto-assign synthetic_profile_N to match append_config selectors
            doc = self.env.add_document(
                fixtures.synthetic_doc("CPI", 10 + idx),
                rows=default_rows(start=idx * 2, value_start=idx * 10),
                global_table_number=idx,
            )
            docs.append(doc)
        config = fixtures.append_config(
            docs,
            fusion_id="synthetic_three_source_append",
        )
        report = self.run_fusion(config)
        self.assertEqual(report["status"], fusion.STATUS_FUSED)
        rows = self.dataset_rows("synthetic_three_source_append")
        self.assertEqual(len(rows), 6)  # 2 rows × 3 sources
        self.assertEqual(
            {row["source_id"] for row in rows},
            {"source_1", "source_2", "source_3"},
        )
        lineage = (
            self.env.fused / "synthetic_three_source_append" / "source_lineage.csv"
        ).read_text(encoding="utf-8")
        self.assertEqual(lineage.count("appended"), 6)

    # ------------------------------------------------------------------
    # Edge case D4: composite two-column join key fusion
    # ------------------------------------------------------------------
    def test_composite_join_key_fusion_matches_on_two_columns(self):
        """Fusion with period+region composite key matches correctly."""
        left_rows = [
            {"period_label": "2020-01", "calendar": "Gregorian", "region": "AA", "value": "10", "value__unit": "percent"},
            {"period_label": "2020-02", "calendar": "Gregorian", "region": "BB", "value": "11", "value__unit": "percent"},
        ]
        right_rows = [
            {"period_label": "2020-01", "calendar": "Gregorian", "region": "AA", "value": "20", "value__unit": "percent"},
            {"period_label": "2020-02", "calendar": "Gregorian", "region": "CC", "value": "21", "value__unit": "percent"},  # BB→CC: no match for left row 2
        ]
        left = self.env.add_document(
            fixtures.synthetic_doc("CPI", 20),
            rows=left_rows,
            data_fields=["period_label", "calendar", "region", "value", "value__unit"],
            global_table_number=1,
        )
        right = self.env.add_document(
            fixtures.synthetic_doc("CPI", 21),
            rows=right_rows,
            data_fields=["period_label", "calendar", "region", "value", "value__unit"],
            global_table_number=2,
        )
        config = fixtures.join_config(
            left, right,
            fusion_id="synthetic_composite_fusion",
            join_type="outer",
            include_join_keys=False,
            allow_unmatched=True,
        )
        config["join_keys"] = [
            {"name": "period", "left": "period_label", "right": "period_label", "type": "period"},
            {"name": "region", "left": "region", "right": "region", "type": "text"},
        ]
        config["compatibility"]["require_same_calendar"] = False
        report = self.run_fusion(config)
        self.assertEqual(report["status"], fusion.STATUS_FUSED)
        self.assertEqual(report["summary"]["unmatched_left"], 1)
        self.assertEqual(report["summary"]["unmatched_right"], 1)
        rows = self.dataset_rows("synthetic_composite_fusion")
        # Only 2020-01/AA matches; 2020-02/BB is left-unmatched; 2020-02/CC is right-unmatched
        self.assertEqual(len(rows), 3)
        matched = [
            row for row in rows
            if row["left__document_id"] and row["right__document_id"]
        ]
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0]["period_label"], "2020-01")
        self.assertEqual(matched[0]["left_value"], "10")
        self.assertEqual(matched[0]["right_value"], "20")

    # ------------------------------------------------------------------
    # Edge case D5: blank keys are never matched in fusion output
    # ------------------------------------------------------------------
    def test_blank_keys_are_never_matched_in_fusion_output(self):
        """Rows with blank join-key components must not appear in matched output."""
        left_rows = [
            {"period_label": "",        "calendar": "Gregorian", "value": "10", "value__unit": "percent"},
            {"period_label": "2020-01", "calendar": "Gregorian", "value": "11", "value__unit": "percent"},
        ]
        right_rows = [
            {"period_label": "",        "calendar": "Gregorian", "value": "20", "value__unit": "percent"},
            {"period_label": "2020-01", "calendar": "Gregorian", "value": "21", "value__unit": "percent"},
        ]
        left, right, config = self.pair(
            left_rows=left_rows,
            right_rows=right_rows,
            config_kwargs={"join_type": "outer", "allow_unmatched": True},
        )
        for source in config["sources"]:
            source.pop("period_column", None)

        # 1. Full pipeline: fusion is rejected by validation because of blank join keys
        report = self.run_fusion(config)
        self.assertEqual(report["status"], fusion.STATUS_REJECTED)
        self.assertTrue(any("blank join key" in err for err in report.get("errors", [])))
        self.assertFalse((self.env.fused / config["fusion_id"]).exists())

        # 2. Direct engine check: _join_rows never pairs blank keys as matched
        sources, _, _ = validator.resolve_sources(
            config, self.env.documents, output_root=self.env.processed
        )
        validation = {"relationship_validation": {"expected_output_rows": 3}}
        result, err = fusion._join_rows(config, sources, validation)
        self.assertIsNone(err)
        # Should have 3 rows: 1 matched (2020-01), 1 left_unmatched, 1 right_unmatched
        rows = result["rows"]
        self.assertEqual(len(rows), 3)
        # Verify matched rows do NOT have blank keys
        matched_lineage = [l for l in result["lineage"] if l["relationship"] == "matched"]
        self.assertEqual(len(matched_lineage), 2)  # 1 matched output row has 2 lineage entries (left & right)
        for entry in matched_lineage:
            self.assertEqual(entry["join_key_values"], "period=2020-01; calendar=Gregorian")
        relationships = [entry["relationship"] for entry in result["lineage"]]
        self.assertEqual(relationships.count("matched"), 2)
        self.assertEqual(relationships.count("left_unmatched"), 2)
        self.assertEqual(relationships.count("right_unmatched"), 2)

        left_only = [
            row for row in rows
            if row["left__document_id"] and not row["right__document_id"]
        ]
        right_only = [
            row for row in rows
            if row["right__document_id"] and not row["left__document_id"]
        ]
        self.assertEqual(len(left_only), 1)
        self.assertEqual(len(right_only), 1)
        self.assertEqual(left_only[0]["join_key_values"], "period=; calendar=Gregorian")
        self.assertEqual(right_only[0]["join_key_values"], "period=; calendar=Gregorian")

    # ------------------------------------------------------------------
    # Edge case D6: empty source table is rejected
    # ------------------------------------------------------------------
    def test_empty_source_table_is_rejected(self):
        """A source with header rows but zero data rows must cause fusion rejection."""
        left = self.env.add_document(
            fixtures.synthetic_doc("CPI", 30),
            rows=[],  # zero data rows
            table_profile="empty_left",
            global_table_number=1,
        )
        right = self.env.add_document(
            fixtures.synthetic_doc("CPI", 31),
            rows=default_rows(),
            table_profile="empty_right",
            global_table_number=2,
        )
        config = fixtures.join_config(
            left, right,
            fusion_id="synthetic_empty_source",
            left_profile="empty_left",
            right_profile="empty_right",
        )
        report = self.run_fusion(config)
        # Zero matched rows on an inner join with no unmatched allowed → REJECTED
        self.assertEqual(report["status"], fusion.STATUS_REJECTED)
        self.assertFalse((self.env.fused / config["fusion_id"]).exists())
        self.assertTrue(
            any("no data rows" in err.casefold() for err in report.get("errors", []))
        )

    # ------------------------------------------------------------------
    # Edge case D7: real CPI source resolution (skipped if no real data)
    # ------------------------------------------------------------------
    def test_real_cpi_source_resolution(self):
        """
        Resolve sources against the real CPI_3c38829f163b harmonized output.

        SYNTHETIC FIXTURE NOTE: The *config* used here is synthetic (technical
        test only), but it points at real harmonized CSV files from the project's
        data/processed directory.  This verifies that resolve_sources can load
        real output without error.  It does NOT assert any real statistical value.
        """
        project_root = pathlib.Path(__file__).resolve().parent.parent
        real_doc_dir = project_root / "data" / "processed" / "CPI_3c38829f163b"
        harmonization_report = real_doc_dir / "harmonized" / "harmonization_report.json"
        if not harmonization_report.exists():
            self.skipTest("Real CPI_3c38829f163b harmonized data not present; skipping real-data test.")

        report_data = json.loads(harmonization_report.read_text(encoding="utf-8"))
        table_results = report_data.get("table_results", [])
        if not table_results:
            self.skipTest("Real harmonization report has no table_results; skipping.")

        real_doc = {
            "id": "CPI_3c38829f163b",
            "name": "real_cpi_document.pdf",
            "dataset": "CPI",
            "method": "Manual upload",
            "year": 2024,
            "period": "March",
            "size": 0,
            "checksum": "3c38829f163b" + "0" * 52,
        }
        profile_id = table_results[0]["profile_id"]

        # Synthetic one-source append config pointing at the real doc/profile
        config = {
            "fusion_id": "synthetic_real_cpi_resolution_test",
            "name": "Synthetic real-CPI resolution test (technical only, not an ESS result)",
            "version": "1.0.0",
            "operation": "append",
            "sources": [{
                "id": "source_1",
                "dataset": "CPI",
                "document_id": "CPI_3c38829f163b",
                "table_profile": profile_id,
                "required_columns": [],
                "period_column": None,
            }],
            "output_schema": [],
            "compatibility": {"require_same_calendar": False, "require_same_units": False},
            "max_output_rows": 1000000,
            "limitations": ["Synthetic test only — not an ESS statistical result."],
        }
        # resolve_sources should return rows without raising
        try:
            sources, errors, warnings = validator.resolve_sources(
                config,
                [real_doc],
                output_root=project_root / "data" / "processed",
            )
        except Exception as exc:
            self.fail("resolve_sources raised an unexpected exception: " + str(exc))

        self.assertIsInstance(sources, list)
        self.assertEqual(len(sources), 1)
        self.assertIsInstance(sources[0].get("rows"), list)
        self.assertGreater(len(sources[0]["rows"]), 0, "Real CPI harmonized table must have at least one row")
        self.assertEqual(errors, [])
        source = sources[0]
        self.assertEqual(source["document"]["id"], "CPI_3c38829f163b")
        self.assertEqual(source["table_profile"], profile_id)
        self.assertTrue(source["header"])
        self.assertTrue(source["sha256"])
        self.assertTrue(pathlib.Path(source["harmonized_csv"]).is_file())

    def test_real_cross_survey_fusion_execution(self):
        """Cross-survey AgSS and CPI fusion executes atomically and produces 5 output files."""
        import json
        import shutil
        import tempfile
        import registry
        config_path = pathlib.Path("config/fusion/agss_cpi_harvest_inflation_efy2014_2017.json")
        if not config_path.is_file():
            self.skipTest("Cross-survey configuration not found.")
        with config_path.open("r", encoding="utf-8") as handle:
            config = json.load(handle)
        docs, err = registry.load_documents()
        self.assertIsNone(err)
        doc_ids = {d.get("id") for d in docs}
        if not {"AgSS_88f51c4ca198", "CPI_3c38829f163b"}.issubset(doc_ids):
            self.skipTest("Real AgSS/CPI documents are not currently registered.")
        tmp = tempfile.mkdtemp()
        try:
            result = fusion.fuse(config, docs, fused_root=tmp)
            self.assertEqual(result.get("status"), fusion.STATUS_FUSED)
            self.assertEqual(result.get("errors"), [])
            out_dir = pathlib.Path(tmp) / config["fusion_id"]
            self.assertTrue(out_dir.is_dir())
            for fname in (
                "fused_dataset.csv",
                "fusion_report.json",
                "validation_report.json",
                "source_lineage.csv",
                "fusion_summary.txt",
            ):
                self.assertTrue((out_dir / fname).is_file(), f"Missing output file: {fname}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class Stage2FusionTests(unittest.TestCase):
    def _write_saved_fused(self, root, fusion_id, headers, rows):
        import csv
        import json

        fdir = pathlib.Path(root) / fusion_id
        fdir.mkdir(parents=True, exist_ok=True)
        with open(fdir / "fused_dataset.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(headers)
            w.writerows(rows)
        with open(fdir / "fusion_report.json", "w", encoding="utf-8") as f:
            json.dump({"fusion_id": fusion_id, "status": fusion.STATUS_FUSED}, f)

    def test_stage2_append_produces_five_outputs_and_combines_rows(self):
        import csv
        import shutil
        import tempfile

        tmp = tempfile.mkdtemp(prefix="stage2_append_")
        try:
            self._write_saved_fused(
                tmp,
                "saved_a",
                ["survey", "period", "admin_level_1", "metric", "value"],
                [
                    ["AgSS", "2024", "Oromia", "area_ha", "100"],
                    ["AgSS", "2024", "Amhara", "area_ha", "200"],
                ],
            )
            self._write_saved_fused(
                tmp,
                "saved_b",
                ["survey", "period", "admin_level_1", "metric", "value"],
                [
                    ["CPI", "2024", "Oromia", "cpi_index", "110.5"],
                ],
            )
            res = fusion.fuse_saved_datasets(
                fusion_id="gold_append_test",
                left_fusion_id="saved_a",
                right_fusion_id="saved_b",
                operation="append",
                fused_root=tmp,
            )
            self.assertEqual(res.get("status"), fusion.STATUS_FUSED)
            self.assertEqual(res.get("errors"), [])
            self.assertEqual(res.get("summary", {}).get("output_rows"), 3)
            out_dir = pathlib.Path(tmp) / "gold_append_test"
            for fname in (
                "fused_dataset.csv",
                "fusion_report.json",
                "validation_report.json",
                "source_lineage.csv",
                "fusion_summary.txt",
            ):
                self.assertTrue((out_dir / fname).is_file(), f"Missing output file: {fname}")
            with open(out_dir / "fused_dataset.csv", "r", encoding="utf-8") as f:
                rows = list(csv.reader(f))
            self.assertEqual(len(rows), 4)  # header + 3 rows
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_stage2_join_matches_on_shared_key_and_writes_lineage(self):
        import csv
        import shutil
        import tempfile

        tmp = tempfile.mkdtemp(prefix="stage2_join_")
        try:
            self._write_saved_fused(
                tmp,
                "saved_agss",
                ["admin_level_1", "crop_area"],
                [["Oromia", "500"], ["Amhara", "300"]],
            )
            self._write_saved_fused(
                tmp,
                "saved_cpi",
                ["admin_level_1", "cpi_value"],
                [["Oromia", "125.0"], ["Tigray", "130.0"]],
            )
            res = fusion.fuse_saved_datasets(
                fusion_id="gold_join_test",
                left_fusion_id="saved_agss",
                right_fusion_id="saved_cpi",
                operation="join",
                join_key="admin_level_1",
                fused_root=tmp,
            )
            self.assertEqual(res.get("status"), fusion.STATUS_FUSED)
            self.assertEqual(res.get("errors"), [])
            self.assertEqual(res.get("summary", {}).get("output_rows"), 1)
            out_dir = pathlib.Path(tmp) / "gold_join_test"
            with open(out_dir / "source_lineage.csv", "r", encoding="utf-8") as f:
                lineage_rows = list(csv.reader(f))
            self.assertEqual(len(lineage_rows), 3)  # header + 2 source datasets
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_stage2_rejects_same_dataset_or_missing_join_key(self):
        import shutil
        import tempfile

        tmp = tempfile.mkdtemp(prefix="stage2_reject_")
        try:
            self._write_saved_fused(
                tmp,
                "saved_one",
                ["admin_level_1", "val"],
                [["Oromia", "10"]],
            )
            self._write_saved_fused(
                tmp,
                "saved_two",
                ["admin_level_1", "val"],
                [["Oromia", "20"]],
            )
            res_same = fusion.fuse_saved_datasets(
                fusion_id="gold_same",
                left_fusion_id="saved_one",
                right_fusion_id="saved_one",
                operation="append",
                fused_root=tmp,
            )
            self.assertNotEqual(res_same.get("status"), fusion.STATUS_FUSED)
            self.assertTrue(res_same.get("errors"))

            res_bad_key = fusion.fuse_saved_datasets(
                fusion_id="gold_bad_key",
                left_fusion_id="saved_one",
                right_fusion_id="saved_two",
                operation="join",
                join_key="nonexistent_col",
                fused_root=tmp,
            )
            self.assertNotEqual(res_bad_key.get("status"), fusion.STATUS_FUSED)
            self.assertTrue(res_bad_key.get("errors"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_cpi_append_deduplicates_and_fills_efy(self):
        cfg = {
            "fusion_id": "cpi_dedup_unit",
            "name": "CPI Dedup Unit",
            "version": "1.0.0",
            "operation": "append",
            "deduplicate_cpi_months": True,
            "output_schema": [
                {"name": "original::Month", "type": "text"},
                {"name": "overall_cpi_index", "type": "number"},
            ],
        }
        sources = [
            {
                "id": "cpi_jan",
                "dataset": "CPI",
                "document": {"id": "CPI_1", "name": "jan.pdf"},
                "table_profile": "cpi_12m_overall",
                "mapping_version": "1.0.0",
                "harmonized_csv": "jan.csv",
                "header": ["original::Month", "overall_cpi_index"],
                "config": {"column_map": {"original::Month": "original::Month", "overall_cpi_index": "overall_cpi_index"}},
                "rows": [
                    ["January-EFY2017", "469"],
                    ["February", "474.4"],
                ],
            },
            {
                "id": "cpi_feb",
                "dataset": "CPI",
                "document": {"id": "CPI_2", "name": "feb.pdf"},
                "table_profile": "cpi_12m_overall",
                "mapping_version": "1.0.0",
                "harmonized_csv": "feb.csv",
                "header": ["original::Month", "overall_cpi_index"],
                "config": {"column_map": {"original::Month": "original::Month", "overall_cpi_index": "overall_cpi_index"}},
                "rows": [
                    ["February-EFY2017", "474.4"],
                    ["March", "479.5"],
                ],
            },
        ]
        res, err = fusion._append_rows(cfg, sources)
        self.assertIsNone(err)
        months = [r["original::Month"] for r in res["rows"]]
        self.assertEqual(months, ["January-EFY2017", "February-EFY2017", "March-EFY2017"])
        self.assertEqual(len(res["lineage"]), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
