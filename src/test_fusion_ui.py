"""End-to-end UI test for Task 06 Approval -> Results.

The test seeds an isolated SQLite registry, synthetic extraction/quality/
harmonization evidence and a synthetic fusion configuration.  It then opens
app.py with Streamlit's AppTest harness, verifies that authorization stays
locked until validation and reviewer confirmations pass, authorizes one real
(synthetic) fusion, and checks that Results shows the saved files and preview.

The real data/registry, data/processed, data/raw and data/fused directories are
never used.  Synthetic outputs are clearly labelled technical fixtures.

Run from the project root:
    python src/test_fusion_ui.py
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import sys

_SRC_DIR = pathlib.Path(__file__).parent.resolve()
_PROJECT_ROOT = _SRC_DIR.parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import fusion_test_fixtures as fixtures  # noqa: E402

_ENV = fixtures.SyntheticEnvironment()
os_roots = {
    "ESS_REGISTRY_DB": str(_ENV.root / "ess_registry.db"),
    "ESS_PROCESSED_DIR": str(_ENV.processed),
    "ESS_FUSION_CONFIG_DIR": str(_ENV.config_dir),
    "ESS_FUSED_DIR": str(_ENV.fused),
}
os.environ.update(os_roots)

import registry  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

PASS = "\033[92mPASS\033[0m"
FAIL = "\033[91mFAIL\033[0m"
_results = []


def check(label, condition, detail=""):
    status = PASS if condition else FAIL
    suffix = ("  (" + detail + ")") if detail else ""
    print("  [" + status + "] " + label + suffix)
    _results.append((label, condition))


def cleanup():
    _ENV.close()


def seed_registry(docs):
    error = registry.init_db()
    if error:
        return error
    for index, doc in enumerate(docs, start=1):
        payload = dict(doc)
        payload["checksum"] = hashlib.sha256(
            ("task06 synthetic " + doc["id"]).encode("utf-8")
        ).hexdigest()
        payload["sub"] = "03"
        payload["year"] = 2017
        payload["disk_path"] = ""
        payload["method"] = "Technical test fixture"
        payload["status"] = "registered"
        status, error = registry.register_document(payload)
        if error:
            return error
        if status not in {"added", "duplicate"}:
            return "unexpected registry status: " + str(status)
    return None


def default_rows(value_start=10):
    return [
        {
            "period_label": "2020-01",
            "calendar": "Gregorian",
            "value": str(value_start),
            "value__unit": "percent",
        },
        {
            "period_label": "2020-02",
            "calendar": "Gregorian",
            "value": str(value_start + 1),
            "value__unit": "percent",
        },
    ]


def build_fixture():
    left = _ENV.add_document(
        fixtures.synthetic_doc("CPI", 1),
        rows=default_rows(10),
        table_profile="left_profile",
    )
    right = _ENV.add_document(
        fixtures.synthetic_doc("CPI", 2),
        rows=default_rows(20),
        table_profile="right_profile",
    )
    config = fixtures.join_config(
        left,
        right,
        fusion_id="synthetic_ui_fusion",
        left_profile="left_profile",
        right_profile="right_profile",
    )
    config_path = _ENV.config_dir / "synthetic_ui_fusion.json"
    fixtures.write_json(config_path, config)
    return left, right, config, config_path


def find_dataframe_with_columns(at, columns):
    for item in at.dataframe:
        value = getattr(item, "value", None)
        if value is None or not hasattr(value, "columns"):
            continue
        if all(column in value.columns for column in columns):
            return value
    return None


def run_test():
    left, right, config, config_path = build_fixture()
    error = seed_registry(_ENV.documents)
    check("isolated registry seeded", error is None, str(error))
    check("synthetic config written", config_path.is_file(), str(config_path))

    at = AppTest.from_file(str(_PROJECT_ROOT / "app.py"), default_timeout=60).run()
    check("initial app run has no exceptions", len(at.exception) == 0, str(list(at.exception)))

    at.radio(key="nav_page").set_value("✅ Approval").run()
    check("Approval screen renders with a valid config", len(at.exception) == 0, str(list(at.exception)))
    selector = at.selectbox(key="fusion_config_select")
    check("fusion configuration selector exists", selector is not None)
    if selector is not None:
        selector.set_value(0).run()
    check("Approval has no exceptions after config selection", len(at.exception) == 0, str(list(at.exception)))

    authorize = at.button(key="authorize_fusion")
    check("Authorize Fusion button exists", authorize is not None)
    check(
        "authorization is locked before reviewer confirmations",
        authorize is not None and authorize.disabled,
        str(getattr(authorize, "disabled", None)),
    )
    reviewed = at.checkbox(key="approval_reviewed_" + config["fusion_id"])
    justified = at.checkbox(key="approval_justified_" + config["fusion_id"])
    check("review confirmation checkbox exists", reviewed is not None)
    check("justification confirmation checkbox exists", justified is not None)
    if reviewed is not None:
        reviewed.check().run()
    if justified is not None:
        justified.check().run()
    authorize = at.button(key="authorize_fusion")
    check(
        "authorization unlocks after checks and confirmations",
        authorize is not None and not authorize.disabled,
        str(getattr(authorize, "disabled", None)),
    )
    check("Approval still has no exceptions", len(at.exception) == 0, str(list(at.exception)))

    if authorize is not None and not authorize.disabled:
        authorize.click().run()
    check(
        "authorization action has no exceptions",
        len(at.exception) == 0,
        str(list(at.exception)),
    )
    target = _ENV.fused / config["fusion_id"]
    for name in (
        "fused_dataset.csv",
        "fusion_report.json",
        "validation_report.json",
        "source_lineage.csv",
        "fusion_summary.txt",
    ):
        check("saved output: " + name, (target / name).is_file(), str(target / name))
    report = {}
    if (target / "fusion_report.json").is_file():
        report = json.loads((target / "fusion_report.json").read_text(encoding="utf-8"))
    check("saved fusion status is Fused", report.get("status") == "Fused", str(report.get("status")))
    check(
        "saved fusion has two output rows",
        report.get("summary", {}).get("output_rows") == 2,
        str(report.get("summary", {}).get("output_rows")),
    )

    at.radio(key="nav_page").set_value("📤 Results").run()
    check("Results screen renders after authorization", len(at.exception) == 0, str(list(at.exception)))
    result_selector = at.selectbox(key="fusion_result_select")
    check("Results lists the saved fused dataset", result_selector is not None)
    preview = find_dataframe_with_columns(at, ["period_label", "left_value", "right_value"])
    check("Results shows the real saved fused preview", preview is not None)
    if preview is not None:
        check("preview contains two rows", len(preview) == 2, str(len(preview)))
        check(
            "preview values come from the saved sources",
            preview.iloc[0]["left_value"] == "10"
            and preview.iloc[0]["right_value"] == "20",
            str(preview.iloc[0].to_dict()),
        )
    lineage = find_dataframe_with_columns(at, ["relationship", "source_id"])
    check("Results shows source lineage", lineage is not None)
    page_text = " ".join(
        str(getattr(item, "value", ""))
        for collection in (at.markdown, at.caption, at.warning, at.error, at.info)
        for item in collection
    )
    check(
        "Results does not contain the old demonstration table",
        "DEMONSTRATION ONLY" not in page_text
        and "DEMO-ITEM" not in page_text,
    )
    check(
        "Results explicitly identifies saved output",
        "Saved CSV" in page_text or "Fused dataset preview" in page_text,
    )
    check(
        "Results source lineage covers both sources",
        (target / "source_lineage.csv").is_file()
        and (target / "source_lineage.csv").read_text(encoding="utf-8").count("\n") >= 4,
    )


def main():
    try:
        run_test()
        total = len(_results)
        passed = sum(1 for _, ok in _results if ok)
        print("\n=== Results: " + str(passed) + "/" + str(total) + " passed ===")
        failed = [name for name, ok in _results if not ok]
        if failed:
            print("FAILED:")
            for name in failed:
                print("  - " + name)
            sys.exit(1)
        print("All fusion UI tests passed.")
    finally:
        cleanup()


if __name__ == "__main__":
    main()
