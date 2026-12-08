"""Tests for src/validator.py - Task 06 validation engine.

All data in this file is synthetic and clearly labelled.  No ESS statistical
observation is created or changed.  Test fixtures are written to isolated
temporary roots; real data/processed and data/raw are never used.

Run from the project root:
    python src/test_validator.py
"""

from __future__ import annotations

import copy
import pathlib
import sys
import unittest

_SRC_DIR = pathlib.Path(__file__).resolve().parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import fusion_test_fixtures as fixtures  # noqa: E402
import validator  # noqa: E402


def default_rows(start=1, count=2):
    rows = []
    for index in range(count):
        period = "2020-" + str(start + index).zfill(2)
        rows.append({
            "period_label": period,
            "calendar": "Gregorian",
            "value": str(10 + index),
            "value__unit": "percent",
        })
    return rows


class ValidatorTests(unittest.TestCase):
    def setUp(self):
        self.env = fixtures.SyntheticEnvironment()

    def tearDown(self):
        self.env.close()

    def pair(self, left_rows=None, right_rows=None, left_kwargs=None,
             right_kwargs=None, config_kwargs=None, left_profile="left_profile",
             right_profile="right_profile"):
        left_kwargs = dict(left_kwargs or {})
        right_kwargs = dict(right_kwargs or {})
        left = self.env.add_document(
            fixtures.synthetic_doc("CPI", 1),
            rows=left_rows if left_rows is not None else default_rows(),
            table_profile=left_profile,
            **left_kwargs,
        )
        right = self.env.add_document(
            fixtures.synthetic_doc("CPI", 2),
            rows=right_rows if right_rows is not None else default_rows(),
            table_profile=right_profile,
            **right_kwargs,
        )
        config = fixtures.join_config(
            left,
            right,
            left_profile=left_profile,
            right_profile=right_profile,
            **(config_kwargs or {}),
        )
        return left, right, config

    def validate(self, config):
        return validator.validate_fusion(
            config, self.env.documents, output_root=self.env.processed
        )

    # ------------------------------------------------------------------
    # Schema
    # ------------------------------------------------------------------
    def test_valid_one_to_one_schema_and_relationship(self):
        left, right, config = self.pair()
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_VALID)
        self.assertEqual(report["summary"]["errors"], 0)
        self.assertTrue(any(
            source["source_id"] == "left" and source["status"] == validator.STATUS_VALID
            for source in report["sources"]
        ))

    def test_missing_required_column_is_error(self):
        _, _, config = self.pair()
        config["sources"][0]["required_columns"].append("required_but_missing")
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        self.assertTrue(any(
            "required_but_missing" in message for message in report["errors"]
        ))

    def test_duplicate_column_names_are_errors(self):
        left = self.env.add_document(
            fixtures.synthetic_doc("CPI", 1),
            table_profile="left_profile",
            header_override=fixtures.BASE_PROVENANCE + [
                "period_label", "calendar", "value", "value"
            ],
            row_lists=[[
                "SYNTH_CPI_01", "synthetic_cpi_01.pdf", "CPI", "1", "1", "1",
                "tables/page.csv", "left_profile", "1.0.0", "1", "mapped", "ok",
                "2020-01", "Gregorian", "10", "10",
            ]],
        )
        right = self.env.add_document(
            fixtures.synthetic_doc("CPI", 2),
            rows=default_rows(),
            table_profile="right_profile",
        )
        config = fixtures.join_config(
            left, right, left_profile="left_profile",
            right_profile="right_profile",
        )
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        self.assertTrue(any("Duplicate column name" in item for item in report["errors"]))

    def test_unexpected_columns_are_errors_when_exact_columns_requested(self):
        _, _, config = self.pair()
        config["sources"][0]["expected_columns"] = ["period_label", "calendar", "value"]
        config["sources"][0]["exact_columns"] = True
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        self.assertTrue(any("Unexpected column" in item for item in report["errors"]))

    def test_invalid_numeric_value_is_error(self):
        left_rows = default_rows()
        left_rows[0]["value"] = "not-a-number"
        _, _, config = self.pair(left_rows=left_rows)
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        self.assertTrue(any("invalid value" in item for item in report["errors"]))

    def test_missing_period_is_error(self):
        left_rows = default_rows()
        left_rows[0]["period_label"] = ""
        _, _, config = self.pair(left_rows=left_rows)
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        self.assertTrue(any("Reporting period is missing" in item for item in report["errors"]))

    def test_duplicate_records_are_warning(self):
        right_rows = [
            {"period_label": "2020-01", "calendar": "Gregorian", "value": "20", "value__unit": "percent"},
            {"period_label": "2020-01", "calendar": "Gregorian", "value": "20", "value__unit": "percent"},
            {"period_label": "2020-02", "calendar": "Gregorian", "value": "21", "value__unit": "percent"},
        ]
        _, _, config = self.pair(
            right_rows=right_rows,
            config_kwargs={"cardinality": "one_to_many"},
        )
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_VALID_WITH_WARNINGS)
        self.assertTrue(any("duplicate data row" in item for item in report["warnings"]))

    def test_inconsistent_categories_are_warning(self):
        left_rows = default_rows()
        left_rows[0]["category"] = "Food"
        left_rows[1]["category"] = "food"
        _, _, config = self.pair(
            left_rows=left_rows,
            left_kwargs={"data_fields": ["period_label", "calendar", "value", "value__unit", "category"]},
        )
        config["sources"][0]["required_columns"].append("category")
        config["output_schema"].append({
            "name": "category", "source": "left", "column": "category",
            "type": "category",
        })
        report = self.validate(config)
        self.assertTrue(any("inconsistent case/space" in item for item in report["warnings"]))

    # ------------------------------------------------------------------
    # Join keys and cardinality
    # ------------------------------------------------------------------
    def test_missing_join_key_column_is_error(self):
        _, _, config = self.pair()
        config["join_keys"][0]["left"] = "missing_period"
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        self.assertTrue(any("missing_period" in item for item in report["errors"]))

    def test_join_keys_are_not_inferred(self):
        _, _, config = self.pair()
        config.pop("join_keys", None)
        normalized, errors, warnings = validator.validate_fusion_config(config)
        self.assertTrue(any("explicit join_keys" in item for item in errors))

    def test_duplicate_join_keys_fail_one_to_one(self):
        left_rows = default_rows() + [copy.deepcopy(default_rows()[0])]
        _, _, config = self.pair(left_rows=left_rows)
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        self.assertTrue(any("one-to-one" in item for item in report["errors"]))

    def test_one_to_many_join_is_valid(self):
        right_rows = [
            {"period_label": "2020-01", "calendar": "Gregorian", "value": "20", "value__unit": "percent"},
            {"period_label": "2020-01", "calendar": "Gregorian", "value": "21", "value__unit": "percent"},
            {"period_label": "2020-02", "calendar": "Gregorian", "value": "22", "value__unit": "percent"},
        ]
        _, _, config = self.pair(
            right_rows=right_rows,
            config_kwargs={"cardinality": "one_to_many"},
        )
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_VALID)
        self.assertEqual(report["relationship_validation"]["expected_output_rows"], 3)

    def test_many_to_one_join_is_valid(self):
        left_rows = [
            {"period_label": "2020-01", "calendar": "Gregorian", "value": "10", "value__unit": "percent"},
            {"period_label": "2020-01", "calendar": "Gregorian", "value": "11", "value__unit": "percent"},
            {"period_label": "2020-02", "calendar": "Gregorian", "value": "12", "value__unit": "percent"},
        ]
        _, _, config = self.pair(
            left_rows=left_rows,
            config_kwargs={"cardinality": "many_to_one"},
        )
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_VALID)
        self.assertEqual(report["relationship_validation"]["expected_output_rows"], 3)

    def test_many_to_many_is_rejected_by_default(self):
        left_rows = default_rows() + [copy.deepcopy(default_rows()[0])]
        right_rows = default_rows() + [copy.deepcopy(default_rows()[0])]
        _, _, config = self.pair(
            left_rows=left_rows,
            right_rows=right_rows,
            config_kwargs={"cardinality": "many_to_many"},
        )
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        self.assertTrue(any("Many-to-many" in item for item in report["errors"]))

    def test_explicit_many_to_many_still_requires_no_row_multiplication(self):
        left_rows = default_rows() + [copy.deepcopy(default_rows()[0])]
        right_rows = default_rows() + [copy.deepcopy(default_rows()[0])]
        _, _, config = self.pair(
            left_rows=left_rows,
            right_rows=right_rows,
            config_kwargs={
                "cardinality": "many_to_many",
                "allow_many": True,
                "many_justification": "Synthetic technical test justification.",
            },
        )
        normalized, config_errors, config_warnings = validator.validate_fusion_config(config)
        self.assertFalse(config_errors)
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        self.assertTrue(any("row multiplication" in item for item in report["errors"]))

    def test_unmatched_records_are_rejected_by_default(self):
        right_rows = [
            {"period_label": "2020-01", "calendar": "Gregorian", "value": "20", "value__unit": "percent"},
            {"period_label": "2020-03", "calendar": "Gregorian", "value": "22", "value__unit": "percent"},
        ]
        _, _, config = self.pair(right_rows=right_rows)
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        self.assertTrue(any("no join partner" in item for item in report["errors"]))

    def test_unmatched_records_can_be_allowed_after_review(self):
        right_rows = [
            {"period_label": "2020-01", "calendar": "Gregorian", "value": "20", "value__unit": "percent"},
            {"period_label": "2020-03", "calendar": "Gregorian", "value": "22", "value__unit": "percent"},
        ]
        _, _, config = self.pair(
            right_rows=right_rows,
            config_kwargs={
                "join_type": "left",
                "allow_unmatched": True,
            },
        )
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_VALID_WITH_WARNINGS)
        self.assertEqual(report["summary"]["unmatched_left"], 1)
        self.assertEqual(report["summary"]["unmatched_right"], 1)

    def test_blank_join_keys_are_never_matched(self):
        left_rows = default_rows()
        right_rows = default_rows()
        for row in left_rows + right_rows:
            row["period_label"] = ""
        _, _, config = self.pair(left_rows=left_rows, right_rows=right_rows)
        for source in config["sources"]:
            source.pop("period_column", None)
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        self.assertTrue(any("Blank keys are never matched" in item for item in report["errors"]))
        relationship = report["relationship_validation"]
        self.assertEqual(relationship["matched_keys"], 0)
        self.assertEqual(relationship["expected_output_rows"], 0)
        self.assertEqual(relationship["blank_key_rows_left"], 2)
        self.assertEqual(relationship["blank_key_rows_right"], 2)

    def test_no_overlapping_join_keys_is_error(self):
        right_rows = [
            {"period_label": "2099-01", "calendar": "Gregorian", "value": "20", "value__unit": "percent"},
            {"period_label": "2099-02", "calendar": "Gregorian", "value": "21", "value__unit": "percent"},
        ]
        _, _, config = self.pair(right_rows=right_rows)
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        self.assertTrue(any("no overlapping values" in item for item in report["errors"]))

    def test_incompatible_join_key_types_are_error(self):
        right_rows = [
            {"period_label": "1", "calendar": "Gregorian", "value": "20", "value__unit": "percent"},
            {"period_label": "2", "calendar": "Gregorian", "value": "21", "value__unit": "percent"},
        ]
        _, _, config = self.pair(right_rows=right_rows)
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        self.assertTrue(any("incompatible source types" in item for item in report["errors"]))

    # ------------------------------------------------------------------
    # Compatibility, units and provenance
    # ------------------------------------------------------------------
    def test_calendar_mismatch_is_error(self):
        right_rows = default_rows()
        for row in right_rows:
            row["calendar"] = "Ethiopian"
        _, _, config = self.pair(right_rows=right_rows)
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        self.assertTrue(any("Calendar mismatch" in item for item in report["errors"]))

    def test_unit_mismatch_is_error(self):
        left_rows = default_rows()
        for row in left_rows:
            row["value__unit"] = "index"
        _, _, config = self.pair(left_rows=left_rows)
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        self.assertTrue(any("Unit mismatch" in item for item in report["errors"]))

    def test_provenance_mismatch_is_error(self):
        left_rows = default_rows()
        left_rows[0]["document_id"] = "SYNTH_OTHER_DOCUMENT"
        _, _, config = self.pair(left_rows=left_rows)
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        self.assertTrue(any("Provenance column 'document_id'" in item for item in report["errors"]))

    def test_missing_provenance_column_is_error(self):
        header = [column for column in fixtures.BASE_PROVENANCE if column != "dataset"]
        header += ["period_label", "calendar", "value", "value__unit"]
        left = self.env.add_document(
            fixtures.synthetic_doc("CPI", 1),
            table_profile="left_profile",
            header_override=header,
            row_lists=[[
                "SYNTH_CPI_01", "synthetic_cpi_01.pdf", "1", "1", "1",
                "tables/page.csv", "left_profile", "1.0.0", "1", "mapped", "ok",
                "2020-01", "Gregorian", "10", "percent",
            ]],
        )
        right = self.env.add_document(
            fixtures.synthetic_doc("CPI", 2),
            rows=default_rows(),
            table_profile="right_profile",
        )
        config = fixtures.join_config(
            left, right, left_profile="left_profile",
            right_profile="right_profile",
        )
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        self.assertTrue(any("provenance column 'dataset'" in item for item in report["errors"]))

    def test_missing_extraction_quality_and_harmonization_are_errors(self):
        left, right, config = self.pair(
            left_kwargs={
                "omit_extraction": True,
                "omit_quality": True,
                "omit_harmonization": True,
            }
        )
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        joined = "\n".join(report["errors"])
        self.assertIn("no extraction output", joined)
        self.assertIn("no quality assessment", joined)
        self.assertIn("no harmonization report", joined)

    def test_missing_table_selector_result_is_error(self):
        left, right, config = self.pair(
            left_kwargs={"omit_table_result": True}
        )
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        self.assertTrue(any("No harmonized table matched" in item for item in report["errors"]))

    def test_poor_quality_is_rejected(self):
        _, _, config = self.pair(left_kwargs={"quality_status": "Poor"})
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        self.assertTrue(any("quality status is 'Poor'" in item for item in report["errors"]))

    def test_needs_review_quality_is_warning(self):
        _, _, config = self.pair(left_kwargs={"quality_status": "Needs Review"})
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_VALID_WITH_WARNINGS)
        self.assertTrue(any("Needs Review" in item for item in report["warnings"]))

    # ------------------------------------------------------------------
    # Append and referential checks
    # ------------------------------------------------------------------
    def test_compatible_append_is_valid(self):
        left = self.env.add_document(
            fixtures.synthetic_doc("CPI", 1),
            rows=default_rows(),
            table_profile="synthetic_profile_1",
        )
        right = self.env.add_document(
            fixtures.synthetic_doc("CPI", 2),
            rows=default_rows(start=3),
            table_profile="synthetic_profile_2",
        )
        config = fixtures.append_config([left, right])
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_VALID)
        self.assertEqual(report["relationship_validation"]["expected_output_rows"], 4)

    def test_incompatible_append_types_are_error(self):
        left = self.env.add_document(
            fixtures.synthetic_doc("CPI", 1),
            rows=default_rows(),
            table_profile="synthetic_profile_1",
        )
        right_rows = default_rows(start=3)
        right_rows[0]["value"] = "not numeric"
        right = self.env.add_document(
            fixtures.synthetic_doc("CPI", 2),
            rows=right_rows,
            table_profile="synthetic_profile_2",
        )
        config = fixtures.append_config([left, right])
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        self.assertTrue(any("incompatible inferred types" in item or "invalid value" in item for item in report["errors"]))

    def test_append_unit_mismatch_is_error(self):
        left = self.env.add_document(
            fixtures.synthetic_doc("CPI", 1),
            rows=default_rows(),
            table_profile="synthetic_profile_1",
        )
        right_rows = default_rows(start=3)
        for row in right_rows:
            row["value__unit"] = "index"
        right = self.env.add_document(
            fixtures.synthetic_doc("CPI", 2),
            rows=right_rows,
            table_profile="synthetic_profile_2",
        )
        config = fixtures.append_config([left, right])
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        self.assertTrue(any("Unit mismatch" in item for item in report["errors"]))

    def test_referential_integrity_failure_is_error(self):
        left = self.env.add_document(
            fixtures.synthetic_doc("CPI", 1),
            rows=default_rows(),
            table_profile="synthetic_profile_1",
        )
        right_rows = default_rows(start=3)
        for row in right_rows:
            row["value"] = str(int(row["value"]) + 10)
        right = self.env.add_document(
            fixtures.synthetic_doc("CPI", 2),
            rows=right_rows,
            table_profile="synthetic_profile_2",
        )
        config = fixtures.append_config([left, right])
        config["referential_checks"] = [{
            "name": "values_must_exist",
            "left_source": "source_1",
            "left_column": "value",
            "right_source": "source_2",
            "right_column": "value",
        }]
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        self.assertTrue(any("no matching right value" in item for item in report["errors"]))

    # ------------------------------------------------------------------
    # CPI / AgSS guard
    # ------------------------------------------------------------------
    def test_cpi_agss_cross_dataset_is_rejected_without_bridge(self):
        left = fixtures.synthetic_doc("CPI", 1, "synthetic_cpi.pdf")
        right = fixtures.synthetic_doc("AgSS", 2, "synthetic_agss.pdf")
        config = fixtures.join_config(
            left, right, left_profile="left_profile", right_profile="right_profile"
        )
        report = self.validate(config)
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        self.assertTrue(any("Cross-dataset fusion is rejected" in item for item in report["errors"]))
        self.assertTrue(any("CPI and AgSS" in item for item in report["errors"]))

    def test_cross_dataset_bridge_declaration_is_a_warning_not_proof(self):
        left = fixtures.synthetic_doc("CPI", 1, "synthetic_cpi.pdf")
        right = fixtures.synthetic_doc("AgSS", 2, "synthetic_agss.pdf")
        config = fixtures.join_config(
            left, right, left_profile="left_profile", right_profile="right_profile",
            compatibility={
                "cross_dataset_bridge": {
                    "available": True,
                    "bridge_id": "SYNTHETIC-BRIDGE",
                    "mapping_version": "1.0.0",
                    "description": "Synthetic technical test bridge only.",
                }
            },
        )
        normalized, errors, warnings = validator.validate_fusion_config(config)
        self.assertFalse(errors)
        self.assertTrue(any("does not prove statistical equivalence" in item for item in warnings))


    # ------------------------------------------------------------------
    # Edge case D1: composite multi-column join keys
    # ------------------------------------------------------------------
    def test_composite_multi_column_join_keys_are_validated(self):
        """Validator correctly handles configs with two explicit join key columns."""
        env = fixtures.SyntheticEnvironment()
        try:
            left_rows = [
                {"period_label": "2020-01", "calendar": "Gregorian", "region": "AA", "value": "10", "value__unit": "percent"},
                {"period_label": "2020-02", "calendar": "Gregorian", "region": "BB", "value": "11", "value__unit": "percent"},
            ]
            right_rows = [
                {"period_label": "2020-01", "calendar": "Gregorian", "region": "AA", "value": "20", "value__unit": "percent"},
                {"period_label": "2020-02", "calendar": "Gregorian", "region": "BB", "value": "21", "value__unit": "percent"},
            ]
            left = env.add_document(
                fixtures.synthetic_doc("CPI", 10),
                rows=left_rows,
                data_fields=["period_label", "calendar", "region", "value", "value__unit"],
                table_profile="composite_left",
            )
            right = env.add_document(
                fixtures.synthetic_doc("CPI", 11),
                rows=right_rows,
                data_fields=["period_label", "calendar", "region", "value", "value__unit"],
                table_profile="composite_right",
            )
            # Three-key join: period_label + calendar + region
            config = fixtures.join_config(
                left, right,
                fusion_id="synthetic_composite_key_test",
                left_profile="composite_left",
                right_profile="composite_right",
                include_join_keys=False,
            )
            config["join_keys"] = [
                {"name": "period", "left": "period_label", "right": "period_label", "type": "period"},
                {"name": "calendar", "left": "calendar", "right": "calendar", "type": "text"},
                {"name": "region", "left": "region", "right": "region", "type": "text"},
            ]
            report = validator.validate_fusion(
                config,
                env.documents,
                output_root=env.processed,
            )
            self.assertEqual(report["overall_status"], validator.STATUS_VALID)
            self.assertEqual(report["relationship_validation"]["matched_keys"], 2)
        finally:
            env.close()

    # ------------------------------------------------------------------
    # Edge case D2: blank key regression with allow_unmatched
    # ------------------------------------------------------------------
    def test_blank_keys_with_allow_unmatched_produce_zero_matched_keys(self):
        """Blank join keys are never matched even when allow_unmatched=True."""
        left_rows = default_rows()
        right_rows = default_rows()
        for row in left_rows + right_rows:
            row["period_label"] = ""
        _, _, config = self.pair(left_rows=left_rows, right_rows=right_rows)
        # Allow unmatched so the error is about blank keys specifically
        config["compatibility"]["allow_unmatched"] = True
        for source in config["sources"]:
            source.pop("period_column", None)
        report = self.validate(config)
        # Blank keys = all keys are blank → zero matches → still INVALID
        self.assertEqual(report["overall_status"], validator.STATUS_INVALID)
        rel = report["relationship_validation"]
        self.assertEqual(rel["matched_keys"], 0)
        self.assertEqual(rel["blank_key_rows_left"], 2)
        self.assertEqual(rel["blank_key_rows_right"], 2)

    # ------------------------------------------------------------------
    # Cross-survey bridge validation
    # ------------------------------------------------------------------
    def test_real_cross_survey_config_validation(self):
        """Cross-survey AgSS and CPI configuration validates successfully with declared bridge."""
        import json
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
        report = validator.validate_fusion(config, docs)
        self.assertEqual(report["overall_status"], validator.STATUS_VALID_WITH_WARNINGS)
        self.assertEqual(report["errors"], [])
        self.assertTrue(len(report["warnings"]) > 0)
        bridge_warnings = [
            w for w in report["warnings"]
            if "agss_crop_to_cpi_food_bridge_v1" in w
        ]
        self.assertTrue(len(bridge_warnings) >= 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
