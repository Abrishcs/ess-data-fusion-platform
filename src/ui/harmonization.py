from ui.common import *
from ui.common import _harmonization_status_kind
from ui.extraction import download_extraction_file, extraction_status_label

# SCREEN: HARMONIZATION
# =====================================================================


def render_rule_files(ver, rver):
    rules = st.session_state.rule_files
    with card("rule_files"):
        card_title(
            "Rule and schema files",
            "Upload mapping rules, harmonization configurations or target schemas.",
            badge("Provisional format", "warn"),
        )
        st.warning(
            "The legacy rule/schema envelope is still provisional and is NOT "
            "an agreed ESS format. Excel was discussed earlier with the "
            "supervisor; JSON is used here only because it is easy to check. "
            "Mapping-rule uploads may instead use the harmonization format "
            "documented in config/harmonization/README.md. Those files are "
            "validated by src/harmonizer.py and can be selected on the "
            "Harmonization screen. Target schemas and legacy envelopes are "
            "only structure-checked; nothing uses them yet. Do not ask "
            "economists to prepare either format until it is agreed."
        )
        kind = st.selectbox("File type", RULE_KINDS, key="rule_kind_" + ver)
        files = st.file_uploader(
            "Select a rule or schema file (JSON)",
            type="json",
            accept_multiple_files=True,
            key="rule_up_" + ver,
        )
        file_list = list(files) if files else []
        st.button(
            "Add selected rule/schema files",
            key="rule_add_" + ver,
            type="primary",
            disabled=not file_list,
            on_click=process_rule_uploads,
            args=(kind, file_list),
        )
        if not rules:
            st.markdown(
                empty_state("🗂️", "No rule or schema files", "None stored yet."),
                unsafe_allow_html=True,
            )
            return
        rows = [
            {
                "Type": r["kind"],
                "File": r["name"],
                "Name": r["rule_name"],
                "Version": r["rule_version"],
                "Mapping v.": r.get("mapping_version", ""),
                "Dataset": r.get("dataset", ""),
                "Items / profiles": r.get("item_count", 0),
                "Stored at": r["stored_at"],
                "SHA-256 (first 12)": r["checksum"][:12],
            }
            for r in rules
        ]
        st.dataframe(pd.DataFrame(rows), hide_index=True)
        harmonization_rules = [
            r for r in rules
            if r.get("harmonization") and r.get("payload")
        ]
        if harmonization_rules:
            st.caption(
                "Validated harmonization configurations are available on the "
                "Harmonization screen: "
                + ", ".join(
                    r["name"] + " (" + r.get("dataset", "") + ")"
                    for r in harmonization_rules
                )
                + "."
            )
        config_warnings = [
            (r["name"], warning)
            for r in harmonization_rules
            for warning in r.get("config_warnings", [])
        ]
        if config_warnings:
            with st.expander("Configuration warnings"):
                for rule_name, warning in config_warnings:
                    st.write("- " + rule_name + ": " + warning)
        names = {r["id"]: r["name"] + " (v" + r["rule_version"] + ")" for r in rules}
        widget_key = "rule_rm_sel_" + rver
        st.selectbox(
            "Remove a rule/schema file",
            list(names),
            index=None,
            format_func=lambda x, m=names: m.get(x, x),
            placeholder="Choose a file to remove",
            key=widget_key,
        )
        st.button(
            "Remove selected file",
            key="rule_rm_btn_" + rver,
            on_click=remove_rule_file,
            args=(widget_key,),
            disabled=st.session_state.get(widget_key) is None,
        )


def _harmonization_config_choices(dataset):
    """Return selectable shipped and session-uploaded configs for a dataset."""
    choices = []
    shipped_path = harmonizer.config_path_for_dataset(dataset)
    shipped_config, shipped_errors, shipped_warnings = harmonizer.load_config(
        dataset, shipped_path
    )
    if shipped_config:
        choices.append({
            "key": "shipped:" + str(shipped_path),
            "label": (
                "Shipped configuration · "
                + os.path.basename(str(shipped_path))
                + " · mapping v"
                + str(shipped_config.get("mapping_version", ""))
                + " · "
                + str(len(shipped_config.get("profiles", [])))
                + " profile(s)"
            ),
            "source": "Shipped configuration",
            "config": shipped_config,
            "path": str(shipped_path),
            "warnings": list(shipped_warnings),
        })

    for rule in st.session_state.rule_files:
        if rule.get("kind") != "Mapping rules" or not rule.get("payload"):
            continue
        payload = rule.get("payload") or {}
        if str(payload.get("dataset", "")).casefold() != str(dataset).casefold():
            continue
        choices.append({
            "key": "session:" + rule["id"],
            "label": (
                "Session upload · "
                + rule.get("name", "")
                + " · mapping v"
                + str(payload.get("mapping_version", ""))
                + " · "
                + str(len(payload.get("profiles", [])))
                + " profile(s)"
            ),
            "source": "Session-uploaded configuration",
            "config": payload,
            "path": "",
            "warnings": list(rule.get("config_warnings", [])),
        })
    return choices, shipped_config, shipped_errors, shipped_warnings


def _harmonization_document_state(doc):
    """Load extraction/quality state once for the document selector and panel."""
    extraction, extraction_error = extractor.load_extraction(doc["id"])
    quality_report, quality_error = quality.load_quality_report(doc["id"])
    extraction_label = extraction_status_label(extraction)[0]
    quality_label = (
        str(quality_report.get("overall_status") or "Unknown")
        if quality_report
        else "Not run"
    )
    return {
        "extraction": extraction,
        "extraction_error": extraction_error,
        "extraction_label": extraction_label,
        "quality_report": quality_report,
        "quality_error": quality_error,
        "quality_label": quality_label,
    }


def _harmonized_table_frame(path):
    """Read a harmonized CSV as text so original values are not coerced."""
    if not path or not os.path.isfile(path):
        return None, "The harmonized table CSV is not available."
    try:
        frame = pd.read_csv(
            path,
            dtype=str,
            keep_default_na=False,
            encoding="utf-8",
        )
    except Exception as exc:
        return None, "Could not read the harmonized table: " + str(exc)
    return frame, None


def _harmonization_config_review(config, chosen, doc_id):
    """Render a compact review of the selected mapping configuration."""
    profiles = config.get("profiles", [])
    c1, c2, c3 = st.columns(3)
    c1.metric("Mapping version", str(config.get("mapping_version", "")))
    c2.metric("Profiles", str(len(profiles)))
    c3.metric("Dataset", str(config.get("dataset", "")))
    st.caption(
        "Source: "
        + chosen["source"]
        + (
            " · " + chosen["path"]
            if chosen.get("path")
            else " · session-only upload"
        )
    )
    if config.get("table_source", "raw_extraction") == "normalized_core":
        st.caption(
            "Input tables: the separate normalized core crop tables "
            "(4-column and 6-column). This mapping does not read or modify "
            "the raw generic-grid extraction."
        )
    else:
        st.caption("Input tables: raw extraction tables.")
    st.caption(
        "Unmatched values: "
        + str(config.get("unmatched_value_behavior", "blank"))
        + " (values are not invented or copied as equivalent)."
    )
    bridge = config.get("cross_dataset_bridge", {})
    if isinstance(bridge, dict) and bridge:
        if bridge.get("available"):
            st.warning(
                "This configuration declares a cross-dataset bridge. The "
                "harmonizer does not apply bridges automatically; review it "
                "manually before any later fusion step."
            )
        else:
            st.caption(
                "Cross-dataset bridge: not available. CPI and AgSS remain "
                "separate."
            )

    profile_rows = []
    for profile in profiles:
        source_columns = profile.get("source_schema", {}).get("columns", [])
        target_columns = [
            column.get("name", "")
            for column in profile.get("target_schema", {}).get("columns", [])
            if isinstance(column, dict)
        ]
        value_count = sum(
            len(group.get("values", []))
            for group in profile.get("value_mappings", [])
            if isinstance(group, dict)
        )
        profile_rows.append({
            "Profile": profile.get("id", ""),
            "Source columns": ", ".join(str(item) for item in source_columns),
            "Target columns": ", ".join(str(item) for item in target_columns),
            "Column mappings": len(profile.get("column_mappings", [])),
            "Value mappings": value_count,
            "Period rules": len(profile.get("period_rules", [])),
            "Unit rules": len(profile.get("unit_rules", [])),
        })
    if profile_rows:
        st.dataframe(pd.DataFrame(profile_rows), hide_index=True)
    else:
        st.warning(
            "This configuration has no verified table profiles. A run will "
            "leave every extracted table unmatched; no table is guessed."
        )

    warnings = list(chosen.get("warnings", []))
    if warnings:
        st.warning("\n".join("- " + str(item) for item in warnings))
    limitations = config.get("limitations", [])
    if limitations:
        with st.expander("Configuration limitations"):
            for item in limitations:
                st.write("- " + str(item))

    if chosen.get("path"):
        download_extraction_file(
            "Download mapping configuration (JSON)",
            chosen["path"],
            "dl_harm_cfg_" + doc_id,
            "application/json",
        )
    else:
        st.download_button(
            "Download mapping configuration (JSON)",
            data=json.dumps(config, indent=2, ensure_ascii=False).encode("utf-8"),
            file_name=(
                str(config.get("dataset", "dataset")).lower()
                + "_harmonization_config_v"
                + str(config.get("mapping_version", "unknown"))
                + ".json"
            ),
            mime="application/json",
            key="dl_harm_cfg_upload_" + doc_id,
        )


def _render_harmonization_report(report, doc_id):
    """Render saved harmonization outputs, mappings, review items and warnings."""
    status = str(report.get("overall_status") or "Unknown")
    summary = report.get("summary", {})
    outputs = report.get("outputs", {})
    with card("harm_report"):
        card_title(
            "Harmonization report",
            "Saved outputs for the selected document. Unmatched values stay "
            "blank and are listed for review.",
            badge(status, _harmonization_status_kind(status)),
        )
        if report.get("write_error"):
            st.error(report["write_error"])
        if report.get("errors"):
            st.error("\n".join("- " + str(item) for item in report["errors"]))
        if report.get("quality_assessment", {}).get("available") is False:
            st.warning(
                str(
                    report.get("quality_assessment", {}).get(
                        "note", "No quality report is linked."
                    )
                )
            )

        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("Tables matched", str(summary.get("tables_matched", 0)))
        c2.metric("Rows processed", str(summary.get("rows_processed", 0)))
        c3.metric("Mapped cells", str(summary.get("mapped_cells", 0)))
        c4.metric("Unmatched cells", str(summary.get("unmatched_cells", 0)))
        c5.metric("Review cells", str(summary.get("review_cells", 0)))

        mapping_config = report.get("mapping_config", {})
        st.caption(
            "Configuration: "
            + str(mapping_config.get("name", ""))
            + " · mapping version "
            + str(mapping_config.get("mapping_version", ""))
            + " · dataset "
            + str(report.get("dataset", ""))
        )
        st.caption("Output directory: " + str(outputs.get("output_dir", "")))
        if report.get("table_source") == "normalized_core":
            st.caption(
                "Input source: separate normalized core tables. Raw extraction "
                "and the official raw quality report are unchanged."
            )
            st.caption(
                "Printed '-' and '*' markers stay blank in numeric targets and "
                "are counted as review items. Normalized completeness is a "
                "separate measure, not a replacement for the raw quality verdict."
            )

        download_cols = st.columns(3)
        with download_cols[0]:
            download_extraction_file(
                "Download report (JSON)",
                outputs.get("harmonization_report_json", ""),
                "dl_harm_report_" + doc_id,
                "application/json",
            )
        with download_cols[1]:
            download_extraction_file(
                "Download mapping log (CSV)",
                outputs.get("mapping_log_csv", ""),
                "dl_harm_log_" + doc_id,
                "text/csv",
            )
        with download_cols[2]:
            download_extraction_file(
                "Download summary (TXT)",
                outputs.get("harmonization_summary_txt", ""),
                "dl_harm_summary_" + doc_id,
                "text/plain",
            )

        table_results = report.get("table_results", [])
        st.write("")
        if table_results:
            table_names = {}
            for result in table_results:
                label = (
                    "Table "
                    + str(result.get("global_table_number", ""))
                    + " · page "
                    + str(result.get("page_number", ""))
                    + " · "
                    + str(result.get("profile_id", ""))
                    + " · "
                    + str(result.get("status", ""))
                )
                table_names[result.get("harmonized_csv", "")] = label
            selected_path = st.selectbox(
                "Harmonized table preview",
                list(table_names),
                format_func=lambda x, m=table_names: m.get(x, x),
                key="harm_table_sel_" + doc_id,
            )
            selected_result = next(
                (
                    result for result in table_results
                    if result.get("harmonized_csv") == selected_path
                ),
                None,
            )
            frame, frame_error = _harmonized_table_frame(selected_path)
            if frame_error:
                st.error(frame_error)
            elif frame is not None:
                tech_cols = {
                    "document_id", "original_filename", "dataset", "source_page",
                    "source_table", "source_global_table", "source_csv",
                    "table_profile", "mapping_version", "source_row_number",
                    "source_csv_row", "transformation_status", "review_status",
                }
                clean_cols = [
                    c for c in frame.columns
                    if c not in tech_cols and not str(c).startswith("original::") and not str(c).endswith("__unit")
                ]
                show_tech = st.checkbox(
                    "Show original:: & technical columns",
                    value=False,
                    key="harm_show_tech_" + doc_id,
                )
                shown_frame = frame if (show_tech or not clean_cols) else frame[clean_cols]
                if len(shown_frame) > 100:
                    preview_note = (
                        "Showing the first 100 of " + str(len(shown_frame))
                    )
                else:
                    preview_note = "Showing all " + str(len(shown_frame))
                st.caption(
                    preview_note + " harmonized row(s)."
                )
                st.dataframe(shown_frame.head(100), hide_index=True)
                if selected_result and selected_result.get("warnings"):
                    st.warning(
                        "\n".join(
                            "- " + str(item)
                            for item in selected_result["warnings"]
                        )
                    )
                download_extraction_file(
                    "Download selected harmonized table (CSV)",
                    selected_path,
                    "dl_harm_table_" + doc_id,
                    "text/csv",
                )
        else:
            st.warning(
                "No table matched a configured profile. The extracted tables "
                "are unchanged and remain available on the Extraction screen."
            )

        st.write("")
        tabs = st.tabs(
            [
                "Mapping log",
                "Unmatched and review items",
                "Skipped tables",
                "Warnings",
                "Configuration and limitations",
            ]
        )
        with tabs[0]:
            log_path = outputs.get("mapping_log_csv", "")
            if not log_path or not os.path.isfile(log_path):
                st.caption("No mapping log was produced.")
            else:
                try:
                    log_frame = pd.read_csv(
                        log_path,
                        dtype=str,
                        keep_default_na=False,
                        encoding="utf-8",
                    )
                except Exception as exc:
                    st.error("Could not read the mapping log: " + str(exc))
                    log_frame = None
                if log_frame is not None:
                    if len(log_frame):
                        statuses = ["All"] + sorted(
                            {
                                str(value)
                                for value in log_frame.get(
                                    "transformation_status", []
                                )
                                if str(value)
                            }
                        )
                        status_filter = st.selectbox(
                            "Filter by transformation status",
                            statuses,
                            key="harm_log_filter_" + doc_id,
                        )
                        shown = log_frame
                        if status_filter != "All":
                            shown = log_frame[
                                log_frame["transformation_status"]
                                == status_filter
                            ]
                        st.caption(
                            str(len(shown))
                            + " mapping-log row(s) match; showing the first "
                            "200."
                        )
                        st.dataframe(shown.head(200), hide_index=True)
                    else:
                        st.caption("The mapping log contains no rows.")
                    download_extraction_file(
                        "Download mapping log (CSV)",
                        log_path,
                        "dl_harm_log_tab_" + doc_id,
                        "text/csv",
                    )

        with tabs[1]:
            unmatched = report.get("unmatched_values", [])
            if unmatched:
                st.markdown("**Unmatched values**")
                st.dataframe(pd.DataFrame(unmatched), hide_index=True)
            else:
                st.success("No unmatched values were recorded.")
            review_items = report.get("review_items", [])
            if review_items:
                st.markdown("**All review items**")
                st.caption(
                    "Review items include unmatched, missing, non-numeric and "
                    "period warnings. Every original value remains preserved "
                    "in its table CSV."
                )
                st.dataframe(
                    pd.DataFrame(review_items).head(200), hide_index=True
                )
            else:
                st.caption("No review items were recorded.")

        with tabs[2]:
            skipped = report.get("skipped_tables", [])
            if skipped:
                st.dataframe(pd.DataFrame(skipped), hide_index=True)
                st.caption(
                    "Skipped tables are left in the extraction output and are "
                    "not harmonized or guessed."
                )
            else:
                st.success("No extracted tables were skipped.")

        with tabs[3]:
            warnings = list(report.get("warnings", []))
            config_warnings = report.get("config_validation", {}).get(
                "warnings", []
            )
            if config_warnings:
                st.markdown("**Configuration warnings**")
                st.write("\n".join("- " + str(item) for item in config_warnings))
            if warnings:
                st.markdown("**Run warnings**")
                st.write("\n".join("- " + str(item) for item in warnings))
            if not warnings and not config_warnings:
                st.success("No warnings were recorded.")

        with tabs[4]:
            st.markdown("**Mapping configuration used**")
            st.json(mapping_config)
            config_validation = report.get("config_validation", {})
            if config_validation:
                st.markdown("**Configuration validation**")
                st.json(config_validation)
            limitations = report.get("limitations", [])
            if limitations:
                st.markdown("**Limitations**")
                for item in limitations:
                    st.write("- " + str(item))


def page_harmonization():
    ver = str(st.session_state.ui_version)
    rver = str(st.session_state.reg_version)
    page_header(
        "Data Harmonization Workspace",
        "Standardize extracted tables separately using documented rules.",
    )

    if st.session_state.get("workflow_mode", "All") != "All":
        st.caption("Workflow focus: **" + workflow_focus_label() + "** (change in Documents)")

    documents = filtered_docs()
    if not documents:
        with card("harm_empty"):
            st.markdown(
                empty_state(
                    "🧩",
                    "No registered documents",
                    "Register and extract a PDF before running harmonization.",
                ),
                unsafe_allow_html=True,
            )
        return

    doc_states = {
        doc["id"]: _harmonization_document_state(doc) for doc in documents
    }
    harm_rows = []
    for doc in documents:
        st_info = doc_states[doc["id"]]
        h_rep, h_err = harmonizer.load_harmonization_report(doc["id"])
        if h_err:
            h_badge = "❌ Error"
            matched_t = "-"
            rows_proc = "-"
        elif h_rep is None:
            if st_info["extraction"] is None or st_info["quality_report"] is None:
                h_badge = "❌ Needs Extraction/Quality"
            else:
                h_badge = "⏳ Not harmonized"
            matched_t = "-"
            rows_proc = "-"
        else:
            h_status = h_rep.get("overall_status", "")
            if h_status == harmonizer.STATUS_HARMONIZED:
                h_badge = "✅ Harmonized"
            elif h_status == harmonizer.STATUS_REVIEW:
                h_badge = "⚠️ Harmonized (Review)"
            else:
                h_badge = "❌ " + str(h_status or "Not Harmonized")
            h_sum = h_rep.get("summary", {})
            matched_t = h_sum.get("tables_matched", 0)
            rows_proc = h_sum.get("data_rows_processed", 0)
        harm_rows.append(
            {
                "Select": False,
                "Status": h_badge,
                "Dataset": doc["dataset"],
                "File": doc["name"],
                "Period": period_display(doc),
                "Tables matched": matched_t,
                "Rows": rows_proc,
            }
        )

    with card("harm_all"):
        card_title(
            "Harmonization status by document",
            "See which PDFs are harmonized, or tick files to harmonize in batch.",
        )
        harm_df = pd.DataFrame(harm_rows)
        edited_harm = st.data_editor(
            harm_df,
            hide_index=True,
            disabled=[col for col in harm_df.columns if col != "Select"],
            column_config={
                "Select": st.column_config.CheckboxColumn(
                    "Select",
                    help="Tick documents to harmonize.",
                    default=False,
                )
            },
            key="harm_batch_tbl_" + str(st.session_state.reg_version),
        )
        selected_harm_batch = [
            documents[idx]
            for idx, ticked in enumerate(edited_harm["Select"].tolist())
            if bool(ticked) and idx < len(documents)
        ]
        if selected_harm_batch:
            if st.button(
                "Harmonize selected (" + str(len(selected_harm_batch)) + ")",
                key="harm_batch_btn",
                type="primary",
            ):
                ok_count = 0
                for target_doc in selected_harm_batch:
                    choices, _, _, _ = _harmonization_config_choices(target_doc["dataset"])
                    if not choices:
                        flash("ERROR", "No valid harmonization config for " + target_doc["dataset"])
                        continue
                    chosen_cfg = choices[0]
                    try:
                        with st.spinner("Harmonizing " + target_doc["name"] + "..."):
                            h_res = harmonizer.harmonize_document(
                                target_doc["id"],
                                target_doc,
                                config=chosen_cfg["config"],
                                config_path=chosen_cfg["path"] or None,
                            )
                    except Exception as exc:
                        h_res = {"overall_status": harmonizer.STATUS_NOT_HARMONIZED, "errors": [str(exc)]}
                    if h_res.get("overall_status") in (harmonizer.STATUS_HARMONIZED, harmonizer.STATUS_REVIEW):
                        ok_count += 1
                        log_event("HARMONIZE", target_doc["name"] + ": " + str(h_res.get("overall_status")))
                    else:
                        log_event("HARMONIZE_ERROR", target_doc["name"] + ": failed", "ERROR")
                flash("OK", "Harmonized " + str(ok_count) + " of " + str(len(selected_harm_batch)) + " selected document(s).")
                st.rerun()

        all_harmonized = all(
            r["Status"].startswith("✅") or r["Status"].startswith("⚠️")
            for r in harm_rows
        )
        if all_harmonized:
            st.success("All documents above are harmonized. You are ready for Step 4: Approval.")
        else:
            st.info("Tick any pending document above and click 'Harmonize selected' to standardize its tables.")

    st.write("")
    selected_doc = None
    with st.expander("1. Source document & single-file inspection", expanded=False):
        card_title(
            "1. Source document (optional detail view)",
            "Choose a document to inspect its harmonized tables or mapping details.",
            badge("Separate datasets", "info"),
        )
        names = {}
        for idx, doc in enumerate(documents):
            names[doc["id"]] = (
                doc["dataset"]
                + " · "
                + doc["name"]
                + " ["
                + harm_rows[idx]["Status"]
                + "]"
            )
        selected_id = st.selectbox(
            "Source document",
            list(names),
            index=None,
            format_func=lambda x, m=names: m.get(x, x),
            placeholder="Choose an extracted, quality-assessed document",
            key="harm_src_sel",
        )
        selected_doc = next(
            (doc for doc in documents if doc["id"] == selected_id), None
        )
        if selected_doc is None:
            st.markdown(
                placeholder(
                    "Select a document to review its harmonization prerequisites."
                ),
                unsafe_allow_html=True,
            )
        else:
            state = doc_states[selected_id]
            c1, c2, c3 = st.columns(3)
            c1.metric("Dataset", selected_doc["dataset"])
            c2.metric("Extraction", state["extraction_label"])
            c3.metric("Quality", state["quality_label"])
            st.caption(
                "File: "
                + selected_doc["name"]
                + " · Period: "
                + period_display(selected_doc)
                + " · Document ID: "
                + selected_doc["id"]
            )
            if state["extraction_error"]:
                st.error(state["extraction_error"])
            if state["quality_error"]:
                st.error(state["quality_error"])
            if state["extraction"] is None:
                st.warning(
                    "No extraction output exists. Run extraction on the "
                    "Extraction screen first."
                )
            elif state["extraction"].get("status") not in (
                "completed",
                "completed_with_warnings",
            ):
                st.error(
                    "Extraction status is '"
                    + str(state["extraction"].get("status", "unknown"))
                    + "'. Harmonization cannot run until extraction completes."
                )
            elif state["extraction"].get("status") == "completed_with_warnings":
                st.warning(
                    "Extraction completed with warnings. Review the Extraction "
                    "screen before harmonizing."
                )
            if state["quality_report"] is None:
                st.warning(
                    "No quality report exists. Run quality assessment on the "
                    "Extraction screen before harmonizing."
                )
            else:
                quality_status = str(
                    state["quality_report"].get("overall_status", "Unknown")
                )
                if quality_status in ("Poor", "Not Assessable"):
                    st.warning(
                        "Quality status is '"
                        + quality_status
                        + "'. Harmonization can run, but the source should be "
                        "reviewed before approval."
                    )
                elif quality_status == "Needs Review":
                    st.caption(
                        "Quality status is 'Needs Review'. The report remains "
                        "linked in the harmonization output."
                    )

    if selected_doc is None:
        st.write("")
        render_rule_files(ver, rver)
        return

    state = doc_states[selected_doc["id"]]
    extraction = state["extraction"]
    quality_report = state["quality_report"]
    st.write("")

    choices, _, shipped_errors, shipped_warnings = _harmonization_config_choices(
        selected_doc["dataset"]
    )
    chosen = None
    with st.expander("2. Review mapping configuration", expanded=False):
        card_title(
            "2. Review mapping configuration",
            "The selected file controls column, value, period, unit and "
            "classification mappings.",
            badge("Configuration-driven", "ok"),
        )
        if shipped_errors:
            st.error(
                "The shipped "
                + selected_doc["dataset"]
                + " configuration could not be validated: "
                + "; ".join(shipped_errors)
            )
        if shipped_warnings:
            st.warning("\n".join("- " + str(item) for item in shipped_warnings))
        if not choices:
            st.warning(
                "No validated mapping configuration is available for "
                + selected_doc["dataset"]
                + ". Upload a mapping configuration in the rule-file registry "
                "below, or add the shipped configuration."
            )
        else:
            labels = {choice["key"]: choice["label"] for choice in choices}
            chosen_key = st.selectbox(
                "Mapping configuration",
                list(labels),
                format_func=lambda x, m=labels: m.get(x, x),
                key="harm_cfg_sel_" + selected_doc["id"],
            )
            chosen = next(
                (choice for choice in choices if choice["key"] == chosen_key),
                None,
            )
            if chosen is not None:
                _harmonization_config_review(
                    chosen["config"], chosen, selected_doc["id"]
                )

    st.write("")
    existing_report, existing_report_error = (
        harmonizer.load_harmonization_report(selected_doc["id"])
    )
    if existing_report_error:
        st.error(existing_report_error)
    with st.expander("3. Run harmonization for this document", expanded=False):
        card_title(
            "3. Run harmonization",
            "The source tables are read-only inputs; a completed run "
            "replaces only the document's harmonized/ output directory.",
            badge("Safe re-run", "info"),
        )
        blockers = []
        if extraction is None:
            blockers.append("Run extraction first.")
        elif extraction.get("status") not in (
            "completed",
            "completed_with_warnings",
        ):
            blockers.append("Extraction must complete successfully first.")
        if quality_report is None:
            blockers.append("Run the quality assessment first.")
        if chosen is None:
            blockers.append("Select a validated mapping configuration.")
        if state["extraction_error"]:
            blockers.append("The extraction metadata could not be read.")
        if state["quality_error"]:
            blockers.append("The quality report could not be read.")
        if blockers:
            st.warning("\n".join("- " + item for item in blockers))
        if chosen is not None and not chosen["config"].get("profiles"):
            st.warning(
                "This configuration has no verified profiles. The run will "
                "produce a report with every table unmatched; no values will "
                "be guessed."
            )
        button_label = (
            "Re-run harmonization"
            if existing_report is not None
            else "Run harmonization"
        )
        can_run = not blockers and chosen is not None
        if st.button(
            button_label,
            key="harm_run_btn_" + selected_doc["id"],
            type="primary",
            disabled=not can_run,
        ):
            try:
                with st.spinner(
                    "Harmonizing "
                    + selected_doc["name"]
                    + " with "
                    + str(chosen["config"].get("name", "the selected config"))
                    + "..."
                ):
                    report = harmonizer.harmonize_document(
                        selected_doc["id"],
                        selected_doc,
                        config=chosen["config"],
                        config_path=chosen["path"] or None,
                    )
            except Exception as exc:
                report = None
                log_event(
                    "HARMONIZE_ERROR",
                    selected_doc["name"] + ": unexpected error: " + str(exc),
                    "ERROR",
                )
                st.error("Unexpected harmonization error: " + str(exc))
            if report is not None:
                st.session_state[
                    "_harmonization_result_" + selected_doc["id"]
                ] = report
                summary = report.get("summary", {})
                status = str(report.get("overall_status", "unknown"))
                detail = (
                    selected_doc["name"]
                    + ": "
                    + status
                    + " ("
                    + str(summary.get("tables_matched", 0))
                    + " table(s) matched, "
                    + str(summary.get("tables_skipped", 0))
                    + " skipped, "
                    + str(summary.get("unmatched_cells", 0))
                    + " unmatched cell(s))"
                )
                if status == harmonizer.STATUS_NOT_HARMONIZED and report.get(
                    "errors"
                ):
                    log_event("HARMONIZE_ERROR", detail, "ERROR")
                    flash("ERROR", detail + ". " + str(report["errors"][0]))
                elif status in (
                    harmonizer.STATUS_NOT_HARMONIZED,
                    harmonizer.STATUS_REVIEW,
                ):
                    log_event("HARMONIZE_WARN", detail, "WARN")
                    flash("WARN", detail + ".")
                else:
                    log_event("HARMONIZE", detail)
                    flash("OK", detail + ".")
                if report.get("write_error"):
                    log_event(
                        "HARMONIZE_ERROR",
                        selected_doc["name"] + ": " + report["write_error"],
                        "ERROR",
                    )
                    flash("ERROR", report["write_error"])
                st.rerun()

    st.write("")
    saved_report, report_load_error = harmonizer.load_harmonization_report(
        selected_doc["id"]
    )
    if report_load_error:
        st.error(report_load_error)
    report = saved_report or st.session_state.get(
        "_harmonization_result_" + selected_doc["id"]
    )
    if report is None:
        with card("harm_report_empty"):
            st.markdown(
                empty_state(
                    "🧾",
                    "No harmonization report yet",
                    "Review the configuration, then run harmonization for this "
                    "document. Outputs will appear here and under "
                    "data/processed/<document_id>/harmonized/.",
                ),
                unsafe_allow_html=True,
            )
    else:
        with st.expander("Harmonized table preview & logs", expanded=False):
            _render_harmonization_report(report, selected_doc["id"])

    st.write("")
    with st.expander("Custom rule & schema files (advanced)", expanded=False):
        render_rule_files(ver, rver)


# =====================================================================
