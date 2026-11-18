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


if __name__ == "__main__":
    unittest.main(verbosity=2)
