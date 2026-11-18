"""Synthetic fixtures for Task 06 validator/fusion tests.

These fixtures are technical test data only.  They are not ESS observations
and must never be presented as official statistics.  Every generated document
uses a doc id beginning with ``SYNTH_`` and filenames beginning with
``synthetic_``.
"""

from __future__ import annotations

import copy
import csv
import json
import pathlib
import tempfile


BASE_PROVENANCE = [
    "document_id",
    "original_filename",
    "dataset",
    "source_page",
    "source_table",
    "source_global_table",
    "source_csv",
    "table_profile",
    "mapping_version",
    "source_row_number",
    "transformation_status",
    "review_status",
]


def write_csv(path, fieldnames, rows):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = list(rows)
    with path.open("w", encoding="utf-8", newline="") as handle:
        if rows and not isinstance(rows[0], dict):
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(fieldnames)
            for row in rows:
                writer.writerow(row)
            return
        writer = csv.DictWriter(
            handle,
            fieldnames=fieldnames,
            extrasaction="ignore",
            lineterminator="\n",
        )
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def write_json(path, payload):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def synthetic_doc(dataset="CPI", index=1, filename=None):
    return {
        "id": "SYNTH_" + dataset + "_" + str(index).zfill(2),
        "name": filename or ("synthetic_" + dataset.lower() + "_" + str(index).zfill(2) + ".pdf"),
        "dataset": dataset,
        "method": "Manual upload",
        "year": 2017,
        "period": "March",
        "size": 1024,
        "checksum": "0" * 64,
    }


class SyntheticEnvironment:
    """Build an isolated processed root with extraction/quality/harmonization."""

    def __init__(self):
        self.temp = tempfile.TemporaryDirectory(prefix="ess_fusion_tests_")
        self.root = pathlib.Path(self.temp.name)
        self.processed = self.root / "processed"
        self.fused = self.root / "fused"
        self.config_dir = self.root / "config"
        self.processed.mkdir(parents=True, exist_ok=True)
        self.fused.mkdir(parents=True, exist_ok=True)
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.documents = []

    def close(self):
        self.temp.cleanup()

    def add_document(
        self,
        doc=None,
        rows=None,
        data_fields=None,
        quality_status="Good",
        extraction_status="completed",
        harmonization_status="Harmonized",
        table_status="Harmonized",
        mapping_version="1.0.0",
        table_profile=None,
        global_table_number=1,
        page_number=1,
        table_number=1,
        omit_extraction=False,
        omit_quality=False,
        omit_harmonization=False,
        omit_table_result=False,
        source_csv="tables/page_0001_table_001.csv",
        header_override=None,
        row_lists=None,
        extra_table_result=None,
    ):
        doc = copy.deepcopy(doc or synthetic_doc(index=len(self.documents) + 1))
        table_profile = table_profile or ("synthetic_profile_" + str(len(self.documents) + 1))
        base = self.processed / doc["id"]
        self.documents.append(doc)

        if not omit_extraction:
            write_json(
                base / "extraction_metadata.json",
                {
                    "status": extraction_status,
                    "warnings": (
                        ["Synthetic extraction warning"]
                        if extraction_status == "completed_with_warnings"
                        else []
                    ),
                    "errors": (
                        ["Synthetic extraction failure"]
                        if extraction_status == "failed"
                        else []
                    ),
                    "document": {
                        "id": doc["id"],
                        "filename": doc["name"],
                        "dataset": doc["dataset"],
                    },
                    "tables": [],
                },
            )
        if not omit_quality:
            write_json(
                base / "quality" / "quality_report.json",
                {
                    "schema_version": "1.0",
                    "doc_id": doc["id"],
                    "filename": doc["name"],
                    "dataset": doc["dataset"],
                    "overall_status": quality_status,
                    "summary": {"table_count": 1},
                    "table_results": [],
                    "outputs": {},
                },
            )
        harmonized_dir = base / "harmonized"
        csv_path = harmonized_dir / "harmonized_tables" / (
            "table_" + str(global_table_number).zfill(3) + ".csv"
        )
        if not omit_harmonization:
            data_fields = list(data_fields or ["period_label", "calendar", "value", "value__unit"])
            header = list(header_override or (BASE_PROVENANCE + data_fields))
            if row_lists is not None:
                rows_to_write = row_lists
            else:
                rows_to_write = []
                for index, row in enumerate(rows or [], start=1):
                    item = {
                        "document_id": doc["id"],
                        "original_filename": doc["name"],
                        "dataset": doc["dataset"],
                        "source_page": str(page_number),
                        "source_table": str(table_number),
                        "source_global_table": str(global_table_number),
                        "source_csv": source_csv,
                        "table_profile": table_profile,
                        "mapping_version": mapping_version,
                        "source_row_number": str(index),
                        "transformation_status": "mapped",
                        "review_status": "ok",
                    }
                    item.update(row)
                    rows_to_write.append(item)
            write_csv(csv_path, header, rows_to_write)
            table_results = []
            if not omit_table_result:
                table_results.append({
                    "profile_id": table_profile,
                    "global_table_number": global_table_number,
                    "page_number": page_number,
                    "table_number": table_number,
                    "harmonized_csv": str(csv_path),
                    "harmonized_csv_filename": csv_path.name,
                    "status": table_status,
                    "row_count": len(rows or []),
                    "column_count": len(header),
                })
            if extra_table_result:
                table_results.append(copy.deepcopy(extra_table_result))
            write_json(
                harmonized_dir / "harmonization_report.json",
                {
                    "schema_version": "1.0",
                    "doc_id": doc["id"],
                    "filename": doc["name"],
                    "dataset": doc["dataset"],
                    "overall_status": harmonization_status,
                    "extraction_status": extraction_status,
                    "mapping_config": {
                        "name": "Synthetic mapping (technical test only)",
                        "version": "1.0.0",
                        "mapping_version": mapping_version,
                        "path": "synthetic/mapping.json",
                    },
                    "table_results": table_results,
                    "summary": {
                        "tables_configured": 1,
                        "tables_matched": len(table_results),
                        "rows_written": len(rows or []),
                        "review_rows": 0,
                        "unmatched_rows": 0,
                    },
                    "outputs": {},
                },
            )
        return doc


def join_config(
    left_doc,
    right_doc,
    fusion_id="synthetic_join",
    join_type="inner",
    cardinality="one_to_one",
    allow_unmatched=False,
    allow_many=False,
    many_justification="",
    left_profile=None,
    right_profile=None,
    left_required=None,
    right_required=None,
    output_schema=None,
    compatibility=None,
    include_join_keys=True,
    version="1.0.0",
    max_output_rows=1000000,
):
    source_base = {
        "dataset": left_doc["dataset"],
        "required_columns": left_required
        or ["period_label", "calendar", "value"],
        "period_column": "period_label",
    }
    left_source = dict(source_base)
    left_source.update({
        "id": "left",
        "document_id": left_doc["id"],
        "table_profile": left_profile or "synthetic_profile_1",
    })
    right_source = dict(source_base)
    right_source.update({
        "id": "right",
        "dataset": right_doc["dataset"],
        "document_id": right_doc["id"],
        "table_profile": right_profile or "synthetic_profile_2",
        "required_columns": right_required or ["period_label", "calendar", "value"],
    })
    if output_schema is None:
        output_schema = [
            {"name": "period_label", "source": "left", "column": "period_label", "type": "period"},
            {"name": "calendar", "source": "left", "column": "calendar", "type": "text"},
            {"name": "left_value", "source": "left", "column": "value", "type": "number", "unit": "percent"},
            {"name": "right_value", "source": "right", "column": "value", "type": "number", "unit": "percent"},
        ]
    config = {
        "fusion_id": fusion_id,
        "name": "Synthetic " + fusion_id + " (technical test only)",
        "version": version,
        "description": "Synthetic technical test; not an ESS statistical result.",
        "operation": "join",
        "join_type": join_type,
        "expected_cardinality": cardinality,
        "sources": [left_source, right_source],
        "output_schema": copy.deepcopy(output_schema),
        "compatibility": {
            "allow_unmatched": allow_unmatched,
            "allow_many_to_many": allow_many,
            "many_to_many_justification": many_justification,
            "require_same_calendar": True,
            "require_same_units": True,
        },
        "max_output_rows": max_output_rows,
        "referential_checks": [],
        "limitations": ["Synthetic fixture only."],
    }
    if compatibility:
        config["compatibility"].update(copy.deepcopy(compatibility))
    if include_join_keys:
        config["join_keys"] = [
            {"name": "period", "left": "period_label", "right": "period_label", "type": "period"},
            {"name": "calendar", "left": "calendar", "right": "calendar", "type": "text"},
        ]
    return config


def append_config(
    docs,
    fusion_id="synthetic_append",
    output_schema=None,
    compatibility=None,
    required_columns=None,
    include_source_columns=False,
):
    output_schema = output_schema or [
        {"name": "period_label", "type": "period"},
        {"name": "calendar", "type": "text"},
        {"name": "value", "type": "number", "unit": "percent"},
    ]
    sources = []
    for index, doc in enumerate(docs, start=1):
        source = {
            "id": "source_" + str(index),
            "dataset": doc["dataset"],
            "document_id": doc["id"],
            "table_profile": "synthetic_profile_" + str(index),
            "required_columns": required_columns or ["period_label", "calendar", "value"],
            "period_column": "period_label",
        }
        if include_source_columns:
            source["expected_columns"] = [
                "document_id", "original_filename", "dataset", "source_page",
                "source_table", "source_global_table", "table_profile",
                "mapping_version", "source_row_number", "period_label",
                "calendar", "value", "value__unit",
            ]
        sources.append(source)
    config = {
        "fusion_id": fusion_id,
        "name": "Synthetic " + fusion_id + " (technical test only)",
        "version": "1.0.0",
        "operation": "append",
        "sources": sources,
        "output_schema": copy.deepcopy(output_schema),
        "compatibility": {
            "require_same_calendar": True,
            "require_same_units": True,
        },
        "max_output_rows": 1000000,
        "limitations": ["Synthetic fixture only."],
    }
    if compatibility:
        config["compatibility"].update(copy.deepcopy(compatibility))
    return config
