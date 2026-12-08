from ui.common import *

# SCREEN: EXTRACTION
# =====================================================================
EXTRACTION_STATUS_STYLE = {
    "completed": ("Complete", "ok"),
    "completed_with_warnings": ("Complete with warnings", "warn"),
    "failed": ("Failed", "err"),
}


def extraction_status_label(metadata):
    """Return (label, badge kind) for saved extraction metadata."""
    if metadata is None:
        return "Not started", "pend"
    status = str(metadata.get("status") or "")
    return EXTRACTION_STATUS_STYLE.get(status, (status or "Unknown", "info"))


def download_extraction_file(label, path, key, mime="application/octet-stream"):
    """Render a download button for an existing extraction output file."""
    path = str(path or "")
    if not path or not os.path.isfile(path):
        st.caption(label + ": not available.")
        return
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError as exc:
        st.caption(label + ": could not be read (" + str(exc) + ").")
        return
    st.download_button(
        label,
        data=data,
        file_name=os.path.basename(path),
        mime=mime,
        key=key,
    )


def extraction_table_frame(table):
    """Build a preview frame without inventing or renaming headers."""
    rows, error = extractor.read_table_rows(
        table.get("csv_path", ""), max_rows=51
    )
    if error:
        return None, error
    if not rows:
        return None, "The table CSV contains no rows."
    header = [
        "" if cell is None else str(cell)
        for cell in (table.get("header_original") or [])
    ]
    header_clean = [cell.strip() for cell in header]
    if (
        header_clean
        and all(header_clean)
        and len(set(header_clean)) == len(header_clean)
        and len(rows[0]) == len(header)
    ):
        return pd.DataFrame(rows[1:], columns=header), None
    return (
        pd.DataFrame(rows),
        "Header row is incomplete or duplicated; showing raw extracted rows "
        "without renaming headers.",
    )


def page_extraction():
    documents = filtered_docs()
    page_header(
        "PDF Extraction Workspace",
        "Extract and review real text and tables from registered ESS PDFs.",
    )
    if st.session_state.get("workflow_mode", "All") != "All":
        st.caption("Workflow focus: **" + workflow_focus_label() + "** (change in Documents)")

    if not documents:
        with card("ext_empty"):
            st.markdown(
                empty_state(
                    "📄",
                    "No registered documents",
                    "Add a PDF on the Documents screen before running extraction.",
                ),
                unsafe_allow_html=True,
            )
        return

    selected_table = None
    doc_meta_map = {}
    ext_rows = []
    for doc in documents:
        metadata, meta_err = extractor.load_extraction(doc["id"])
        doc_meta_map[doc["id"]] = (metadata, meta_err)
        if meta_err or (metadata and metadata.get("status") == "failed"):
            badge_txt = "❌ Failed"
        elif metadata and metadata.get("status") == "completed":
            badge_txt = "✅ Extracted"
        elif metadata and metadata.get("status") == "completed_with_warnings":
            badge_txt = "⚠️ Extracted (warnings)"
        else:
            badge_txt = "⏳ Not extracted"

        q_report, q_err = quality.load_quality_report(doc["id"])
        if q_err:
            q_txt = "❌ Error"
        elif q_report is None:
            q_txt = "⏳ Not assessed"
        else:
            q_status = q_report.get("overall_status", "")
            if q_status == quality.STATUS_GOOD:
                q_txt = "✅ Good"
            elif q_status == quality.STATUS_NEEDS_REVIEW:
                q_txt = "⚠️ Needs Review"
            elif q_status in (quality.STATUS_POOR, quality.STATUS_NOT_ASSESSABLE):
                q_txt = "❌ " + str(q_status)
            else:
                q_txt = str(q_status or "⏳ Not assessed")

        ext_rows.append(
            {
                "Select": False,
                "Status": badge_txt,
                "Quality": q_txt,
                "Dataset": doc["dataset"],
                "File": doc["name"],
                "Period": period_display(doc),
                "Pages": "-" if metadata is None else metadata.get("summary", {}).get("pages_processed", 0),
                "Tables": "-" if metadata is None else metadata.get("summary", {}).get("table_count", 0),
            }
        )

    with card("ext_all"):
        card_title(
            "Extraction status by document",
            "See which PDFs are already extracted, or tick files to extract in batch.",
        )
        ext_df = pd.DataFrame(ext_rows)
        edited_ext = st.data_editor(
            ext_df,
            hide_index=True,
            disabled=[col for col in ext_df.columns if col != "Select"],
            column_config={
                "Select": st.column_config.CheckboxColumn(
                    "Select",
                    help="Tick documents to extract.",
                    default=False,
                )
            },
            key="ext_batch_tbl_" + str(st.session_state.reg_version),
        )
        selected_batch = [
            documents[idx]
            for idx, ticked in enumerate(edited_ext["Select"].tolist())
            if bool(ticked) and idx < len(documents)
        ]
        if selected_batch:
            if st.button(
                "Extract & assess quality (" + str(len(selected_batch)) + ")",
                key="ext_batch_btn",
                type="primary",
            ):
                ok_count = 0
                for target_doc in selected_batch:
                    try:
                        with st.spinner("Extracting & assessing " + target_doc["name"] + "..."):
                            res = extractor.extract_document(target_doc)
                    except Exception as exc:
                        res = {"status": "failed", "errors": [str(exc)], "summary": {}, "warnings": []}
                    if res.get("status") in ("completed", "completed_with_warnings"):
                        ok_count += 1
                        log_event("EXTRACT", target_doc["name"] + ": " + str(res.get("status")))
                        try:
                            q_res = quality.assess_document(target_doc["id"], target_doc)
                            st.session_state["_quality_result_" + target_doc["id"]] = q_res
                            log_event("QUALITY", target_doc["name"] + ": " + str(q_res.get("overall_status", "done")))
                        except Exception as q_exc:
                            log_event("QUALITY_ERROR", target_doc["name"] + ": " + str(q_exc), "WARN")
                    else:
                        log_event("EXTRACT_ERROR", target_doc["name"] + ": failed", "ERROR")
                flash("OK", "Extracted & assessed " + str(ok_count) + " of " + str(len(selected_batch)) + " selected document(s).")
                st.rerun()

        all_done = all(
            r["Status"].startswith("✅") or r["Status"].startswith("⚠️")
            for r in ext_rows
        ) and all(
            r["Quality"].startswith("✅") or r["Quality"].startswith("⚠️")
            for r in ext_rows
        )
        if all_done:
            st.success("All documents above are extracted and quality-checked. You are ready for Step 3: Harmonization.")
        else:
            st.info("Tick any pending document above and click 'Extract & assess quality' to prepare it for Harmonization.")

    st.write("")
    left, right = st.columns([1, 2])
    with left:
        with card("ext_src"):
            card_title(
                "1. Source PDF selection",
                "Choose one registered document to preview.",
                badge("pdfplumber", "ok"),
            )
            names = {}
            for idx, d in enumerate(documents):
                names[d["id"]] = d["dataset"] + " · " + d["name"] + " [" + ext_rows[idx]["Status"] + "]"
            selected_id = st.selectbox(
                "Source document",
                list(names),
                index=None,
                format_func=lambda x, m=names: m.get(x, x),
                placeholder="Choose a registered PDF",
                key="ext_src_sel",
            )
            selected_doc = next(
                (d for d in documents if d["id"] == selected_id), None
            )
            st.caption(str(len(documents)) + " document(s) in the registry.")

            existing = None
            metadata_error = None
            if selected_doc is not None:
                existing, metadata_error = extractor.load_extraction(
                    selected_doc["id"]
                )

            if selected_doc is not None:
                disk_path = selected_doc.get("disk_path", "")
                st.caption(
                    "Period: "
                    + period_display(selected_doc)
                    + " · PDF: "
                    + (disk_path or "missing path")
                )
                if not disk_path or not os.path.isfile(disk_path):
                    st.warning(
                        "The registered PDF path is missing or does not point "
                        "to an existing file. Extraction will report a failure."
                    )
                if metadata_error:
                    st.error(metadata_error)

                button_label = (
                    "Re-run extraction"
                    if existing is not None
                    else "Run extraction"
                )
                if st.button(
                    button_label,
                    key="ext_run_btn",
                    type="primary",
                    disabled=not selected_doc,
                ):
                    try:
                        with st.spinner(
                            "Extracting text and tables from "
                            + selected_doc["name"]
                            + "..."
                        ):
                            result = extractor.extract_document(selected_doc)
                    except Exception as exc:  # keep the UI alive on unexpected errors
                        result = {
                            "status": "failed",
                            "summary": {},
                            "warnings": [],
                            "errors": [
                                "Unexpected extraction error: " + str(exc)
                            ],
                        }

                    summary = result.get("summary", {})
                    detail = (
                        selected_doc["name"]
                        + ": "
                        + str(result.get("status", "unknown"))
                        + " ("
                        + str(summary.get("pages_processed", 0))
                        + " pages, "
                        + str(summary.get("table_count", 0))
                        + " tables, "
                        + str(len(result.get("warnings", [])))
                        + " warnings)"
                    )
                    if result.get("status") == "failed":
                        log_event("EXTRACT_ERROR", detail, "ERROR")
                        first_error = (
                            result.get("errors") or ["Unknown extraction error."]
                        )[0]
                        flash("ERROR", detail + ". " + str(first_error))
                    elif result.get("status") == "completed_with_warnings":
                        log_event("EXTRACT_WARN", detail, "WARN")
                        flash("WARN", detail + ".")
                    else:
                        log_event("EXTRACT", detail)
                        flash("OK", detail + ".")
                    if result.get("status") in ("completed", "completed_with_warnings"):
                        try:
                            q_res = quality.assess_document(selected_doc["id"], selected_doc)
                            st.session_state["_quality_result_" + selected_doc["id"]] = q_res
                            log_event("QUALITY", selected_doc["name"] + ": " + str(q_res.get("overall_status", "done")))
                        except Exception as q_exc:
                            log_event("QUALITY_ERROR", selected_doc["name"] + ": " + str(q_exc), "WARN")
                    st.rerun()
            else:
                st.caption(
                    "Select a document to inspect or run extraction."
                )

        st.write("")
        with st.expander("4. Extraction details & warnings", expanded=False):
            status_label, status_kind = extraction_status_label(existing)
            card_title(
                "4. Extraction status",
                "Saved output for the selected document.",
                badge(status_label, status_kind),
            )
            if selected_doc is None:
                st.caption("No source document selected.")
            elif existing is None:
                st.caption(
                    "No extraction has been run for this document yet."
                )
            else:
                summary = existing.get("summary", {})
                c1, c2, c3 = st.columns(3)
                c1.metric(
                    "Pages", str(summary.get("pages_processed", 0))
                )
                c2.metric(
                    "Text pages", str(summary.get("pages_with_text", 0))
                )
                c3.metric("Tables", str(summary.get("table_count", 0)))
                st.caption(
                    "Finished: "
                    + str(existing.get("finished_at", "-"))
                    + " · Duration: "
                    + str(existing.get("duration_seconds", "-"))
                    + "s"
                )
                if summary.get("empty_pages"):
                    st.caption(
                        "Empty pages: "
                        + ", ".join(
                            str(n) for n in summary.get("empty_pages", [])
                        )
                    )
                if summary.get("image_only_pages"):
                    st.caption(
                        "Image-only pages: "
                        + ", ".join(
                            str(n)
                            for n in summary.get("image_only_pages", [])
                        )
                    )
                if summary.get("likely_scanned"):
                    st.warning(
                        "This PDF appears to be scanned/image-only. OCR is not "
                        "implemented, so no text was invented."
                    )
                warnings = existing.get("warnings", [])
                errors = existing.get("errors", [])
                if warnings:
                    with st.expander(
                        "Warnings (" + str(len(warnings)) + ")"
                    ):
                        for warning in warnings:
                            st.write("- " + str(warning))
                if errors:
                    with st.expander("Errors (" + str(len(errors)) + ")"):
                        for error in errors:
                            st.write("- " + str(error))

    with right:
        with st.expander("2. Extracted text preview", expanded=False):
            status_label, status_kind = extraction_status_label(existing)
            card_title(
                "2. Extracted text preview",
                "Page text exactly as extracted from the PDF.",
                badge(status_label, status_kind),
            )
            if selected_doc is None:
                st.markdown(
                    placeholder("Select a document to preview its text."),
                    unsafe_allow_html=True,
                )
            elif existing is None:
                st.markdown(
                    placeholder("Run extraction to preview page text."),
                    unsafe_allow_html=True,
                )
            else:
                pages, text_error = extractor.load_text_pages(
                    selected_doc["id"]
                )
                if text_error:
                    st.error(text_error)
                elif not pages:
                    st.info("No page text was saved for this document.")
                else:
                    page_options = {
                        page["page_number"]: page for page in pages
                    }
                    selected_page = st.selectbox(
                        "Page",
                        list(page_options),
                        format_func=lambda number, p=page_options: (
                            "Page "
                            + str(number)
                            + " · "
                            + str(p[number].get("char_count", 0))
                            + " characters"
                        ),
                        key="ext_text_page_" + selected_doc["id"],
                    )
                    page = page_options[selected_page]
                    st.text_area(
                        "Extracted page text",
                        value=page.get("text", ""),
                        height=300,
                        disabled=True,
                        key=(
                            "ext_text_value_"
                            + selected_doc["id"]
                            + "_"
                            + str(selected_page)
                        ),
                    )
                    st.caption(
                        "Words: "
                        + str(page.get("word_count", 0))
                        + " · Lines: "
                        + str(page.get("line_count", 0))
                        + " · Tables on page: "
                        + str(page.get("table_count", 0))
                    )

        st.write("")
        with st.expander("3. Extracted table preview", expanded=False):
            status_label, status_kind = extraction_status_label(existing)
            card_title(
                "3. Extracted table preview",
                "Raw values and original header rows are preserved.",
                badge(status_label, status_kind),
            )
            if selected_doc is None:
                st.markdown(
                    placeholder("Select a document to preview its tables."),
                    unsafe_allow_html=True,
                )
            elif existing is None:
                st.markdown(
                    placeholder("Run extraction to preview extracted tables."),
                    unsafe_allow_html=True,
                )
            elif not existing.get("tables"):
                st.info(
                    "No tables were detected in this PDF. Text extraction is "
                    "still available above."
                )
            else:
                all_tables = existing.get("tables", [])
                essential_tables = [t for t in all_tables if (t.get("column_count") or 0) >= 2]
                non_ess = len(all_tables) - len(essential_tables)
                show_all_ext = False
                if non_ess > 0:
                    show_all_ext = st.checkbox(
                        "Show " + str(non_ess) + " non-table text block(s) (1-column)",
                        value=False,
                        key="ext_show_all_tbls_" + selected_doc["id"],
                    )
                display_tables = all_tables if (show_all_ext or not essential_tables) else essential_tables
                table_options = {
                    table["global_table_number"]: table
                    for table in display_tables
                }
                selected_table_number = st.selectbox(
                    "Table",
                    list(table_options),
                    format_func=lambda number, t=table_options: (
                        "Page "
                        + str(t[number]["page_number"])
                        + " · Table "
                        + str(t[number]["table_number"])
                        + " · "
                        + str(t[number]["row_count"])
                        + " rows x "
                        + str(t[number]["column_count"])
                        + " columns"
                    ),
                    key="ext_table_sel_" + selected_doc["id"],
                )
                selected_table = table_options[selected_table_number]
                header = [
                    "" if cell is None else str(cell)
                    for cell in (selected_table.get("header_original") or [])
                ]
                st.markdown("**Original extracted header row**")
                st.code(
                    " | ".join(header) if any(cell.strip() for cell in header)
                    else "(empty header row)",
                    language="text",
                )
                frame, frame_note = extraction_table_frame(selected_table)
                if frame_note:
                    st.warning(frame_note)
                if frame is not None:
                    st.dataframe(frame.head(50), hide_index=True)
                    if len(frame) > 50:
                        st.caption(
                            "Showing the first 50 data rows. Download the CSV "
                            "for the complete table."
                        )
                if selected_table.get("warnings"):
                    st.warning(
                        "\n".join(
                            "- " + str(item)
                            for item in selected_table["warnings"]
                        )
                    )
                if not selected_table.get("csv_file"):
                    st.warning(
                        "No CSV was produced for this table; its raw rows are "
                        "preserved in extraction_metadata.json."
                    )

        st.write("")
        with st.expander("5. Source page references and output files", expanded=False):
            status_label, status_kind = extraction_status_label(existing)
            card_title(
                "5. Source page references and output files",
                "Every table keeps its page, table number and original cells.",
                badge(status_label, status_kind),
            )
            if selected_doc is None:
                st.markdown(
                    placeholder("Select a document to see its sources."),
                    unsafe_allow_html=True,
                )
            elif existing is None:
                st.markdown(
                    placeholder("Run extraction to generate output files."),
                    unsafe_allow_html=True,
                )
            else:
                table_rows = [
                    {
                        "Page": table.get("page_number"),
                        "Table": table.get("table_number"),
                        "Rows": table.get("row_count"),
                        "Columns": table.get("column_count"),
                        "Header present": (
                            "No" if table.get("header_is_empty") else "Yes"
                        ),
                        "Possible continuation": (
                            "Yes"
                            if table.get("potential_continuation")
                            else ""
                        ),
                        "CSV": table.get("csv_file") or "not produced",
                    }
                    for table in existing.get("tables", [])
                ]
                if table_rows:
                    st.dataframe(
                        pd.DataFrame(table_rows), hide_index=True
                    )
                else:
                    st.caption("No table references to display.")

                outputs = existing.get("outputs", {})
                st.caption(
                    "Output directory: "
                    + str(outputs.get("output_dir", "not available"))
                )
                download_extraction_file(
                    "Download summary (TXT)",
                    outputs.get("summary_txt", ""),
                    "dl_ext_summary_" + selected_doc["id"],
                    "text/plain",
                )
                download_extraction_file(
                    "Download metadata (JSON)",
                    outputs.get("metadata_json", ""),
                    "dl_ext_meta_" + selected_doc["id"],
                    "application/json",
                )
                download_extraction_file(
                    "Download page text (JSON)",
                    outputs.get("text_json", ""),
                    "dl_ext_text_" + selected_doc["id"],
                    "application/json",
                )
                download_extraction_file(
                    "Download table index (CSV)",
                    outputs.get("table_index_csv", ""),
                    "dl_ext_tidx_" + selected_doc["id"],
                    "text/csv",
                )
                if selected_table is not None:
                    download_extraction_file(
                        "Download selected table (CSV)",
                        selected_table.get("csv_path", ""),
                        "dl_ext_table_" + selected_doc["id"],
                        "text/csv",
                    )

    # ----------------------------------------------------------------
    # 6. Quality Assessment (full-width, below the two-column layout)
    # ----------------------------------------------------------------
    st.write("")
    _render_quality_section(selected_doc)

    if selected_doc is not None and selected_doc.get("dataset") == "AgSS":
        st.write("")
        _render_agss_normalization_section(selected_doc)


def _quality_status_kind(status: str) -> str:
    """Map quality overall_status to a badge kind."""
    return {
        "Good": "ok",
        "Needs Review": "warn",
        "Poor": "err",
        "Not Assessable": "pend",
    }.get(status, "info")


def _render_quality_section(selected_doc):
    """Render the quality assessment panel inside the Extraction screen."""
    with st.expander("6. Data Quality Assessment", expanded=True):
        card_title(
            "6. Data Quality Assessment",
            "Structural checks, completeness, duplicates and data-type "
            "consistency for extracted tables.",
            badge("quality.py", "ok"),
        )

        if selected_doc is None:
            st.markdown(
                placeholder("Select a document to run quality assessment."),
                unsafe_allow_html=True,
            )
            return

        doc_id = selected_doc["id"]

        # Load any existing report
        existing_report, load_err = quality.load_quality_report(doc_id)
        if load_err:
            st.error("Could not load existing quality report: " + load_err)

        # Check extraction state first
        existing_extraction, _ = extractor.load_extraction(doc_id)
        extraction_done = existing_extraction is not None

        col_btn, col_status = st.columns([2, 3])
        with col_btn:
            btn_label = (
                "Re-run quality assessment"
                if existing_report is not None
                else "Run quality assessment"
            )
            run_disabled = not extraction_done
            if st.button(
                btn_label,
                key="quality_run_btn_" + doc_id,
                type="primary",
                disabled=run_disabled,
                help=(
                    "Extraction must be completed before running quality "
                    "assessment."
                    if run_disabled
                    else "Assess quality of extracted tables."
                ),
            ):
                try:
                    with st.spinner(
                        "Assessing quality of " + selected_doc["name"] + "…"
                    ):
                        result = quality.assess_document(doc_id, selected_doc)
                    st.session_state["_quality_result_" + doc_id] = result
                    log_event(
                        "QUALITY",
                        selected_doc["name"]
                        + ": quality assessment complete — "
                        + result.get("overall_status", "unknown"),
                    )
                    flash(
                        "OK",
                        selected_doc["name"]
                        + " quality assessment: "
                        + result.get("overall_status", "unknown"),
                    )
                    st.rerun()
                except Exception as exc:
                    st.error("Quality assessment failed: " + str(exc))

            if not extraction_done:
                st.caption(
                    "⚠ Run extraction on this document first."
                )

        with col_status:
            report = st.session_state.get(
                "_quality_result_" + doc_id, existing_report
            )
            if report is not None:
                overall = report.get("overall_status", "Unknown")
                st.markdown(
                    "**Overall status:** "
                    + badge(overall, _quality_status_kind(overall)),
                    unsafe_allow_html=True,
                )
                qi = report.get("quality_indicators", {})
                comp = qi.get("completeness_pct")
                st.caption(
                    "Completeness: "
                    + (str(comp) + " %" if comp is not None else "N/A")
                    + "  ·  Duplicate rows: "
                    + str(qi.get("duplicate_row_count", 0))
                    + "  ·  Potential duplicates: "
                    + str(qi.get("potential_duplicate_count", 0))
                )
                st.caption(
                    "Structural consistency: "
                    + ("OK" if qi.get("structural_ok") else "Issues found")
                    + "  ·  Data-type issues: "
                    + str(qi.get("dtype_issue_count", 0))
                    + "  ·  Total issues: "
                    + str(qi.get("total_issue_count", 0))
                    + "  ·  Assessed at: "
                    + str(report.get("assessed_at", ""))
                )
                if report.get("write_error"):
                    st.warning(report["write_error"])
                with st.expander("How statuses are assigned"):
                    st.write(report.get("overall_status_formula", ""))
                    st.caption(
                        "Completeness is the total non-missing cell count across "
                        "all assessed tables. It is not an average of table "
                        "percentages and is not a weighted quality score."
                    )
            elif existing_report is None and extraction_done:
                st.caption("No quality report yet. Click 'Run quality assessment'.")
            elif not extraction_done:
                st.caption("Not available — extraction not yet run.")

        # --- Show details if a report is available ---------------------------
        report = st.session_state.get("_quality_result_" + doc_id, existing_report)
        if report is None:
            return

        st.write("")
        # Per-table quality table (focus on essential multi-column tables by default)
        tbl_results = report.get("table_results", [])
        show_all_tbls = False
        display_tbls = tbl_results
        if tbl_results:
            essential_tbls = [t for t in tbl_results if (t.get("column_count") or 0) >= 2]
            non_essential_count = len(tbl_results) - len(essential_tbls)
            if non_essential_count > 0:
                show_all_tbls = st.checkbox(
                    "Show " + str(non_essential_count) + " non-table text block(s) (1-column)",
                    value=False,
                    key="q_show_all_tbls_" + doc_id,
                )
            display_tbls = tbl_results if (show_all_tbls or not essential_tbls) else essential_tbls
            tbl_rows = []
            for t in display_tbls:
                tbl_rows.append({
                    "Page": t.get("page_number", ""),
                    "Table": t.get("table_number", ""),
                    "Rows": t.get("data_row_count", ""),
                    "Cols": t.get("column_count", ""),
                    "Completeness": (
                        str(t.get("completeness_pct")) + " %"
                        if t.get("completeness_pct") is not None
                        else "N/A"
                    ),
                    "Struct OK": "Yes" if t.get("structural_ok") else "No",
                    "Dup rows": t.get("duplicate_row_count", 0),
                    "Potential dup": t.get("potential_duplicate_count", 0),
                    "Type issues": t.get("dtype_issue_count", 0),
                    "Issues": t.get("issue_count", 0),
                    "Status": t.get("overall_status", ""),
                })
            st.markdown("**Per-table quality results (essential data tables)**")
            st.dataframe(pd.DataFrame(tbl_rows), hide_index=True)

        # Issue list with severity filter
        all_issues = []
        for t in display_tbls:
            all_issues.extend(t.get("issues", []))
        for d_iss in report.get("doc_issues", []):
            desc = str(d_iss.get("description", "")).lower()
            if not show_all_tbls and ("single-column" in desc or "text block" in desc):
                continue
            all_issues.append(d_iss)

        if all_issues:
            st.write("")
            st.markdown("**Quality issues**")
            severity_options = ["All", "error", "warning", "info"]
            sev_filter = st.selectbox(
                "Filter by severity",
                severity_options,
                key="quality_sev_filter_" + doc_id,
            )
            filtered = (
                all_issues
                if sev_filter == "All"
                else [i for i in all_issues if i.get("severity") == sev_filter]
            )
            if filtered:
                issue_rows = [
                    {
                        "Severity": iss.get("severity", ""),
                        "Page": (
                            ""
                            if iss.get("page_number") in (None, "")
                            else str(iss.get("page_number"))
                        ),
                        "Table": (
                            ""
                            if iss.get("table_number") in (None, "")
                            else str(iss.get("table_number"))
                        ),
                        "Row reference": iss.get("row_reference", ""),
                        "Column": iss.get("column", ""),
                        "Description": iss.get("description", ""),
                    }
                    for iss in filtered
                ]
                st.dataframe(pd.DataFrame(issue_rows), hide_index=True)
            else:
                st.caption("No issues matching the selected severity.")
        else:
            st.caption("No quality issues were recorded for this document.")

        # Compact summary & downloads
        outputs = report.get("outputs", {})
        with st.expander("Technical summary & downloads", expanded=False):
            summary_path = outputs.get("quality_summary_txt", "")
            if summary_path and os.path.isfile(summary_path):
                try:
                    with open(summary_path, "r", encoding="utf-8") as handle:
                        st.text(handle.read())
                except OSError:
                    pass
            d1, d2, d3 = st.columns(3)
            with d1:
                _download_quality_file(
                    "Download report (JSON)",
                    outputs.get("quality_report_json", ""),
                    "dl_qrep_json_" + doc_id,
                    "application/json",
                )
            with d2:
                _download_quality_file(
                    "Download tables (CSV)",
                    outputs.get("table_quality_csv", ""),
                    "dl_qrep_csv_" + doc_id,
                    "text/csv",
                )
            with d3:
                _download_quality_file(
                    "Download summary (TXT)",
                    outputs.get("quality_summary_txt", ""),
                    "dl_qrep_txt_" + doc_id,
                    "text/plain",
                )


def _render_agss_normalization_section(selected_doc):
    """Render the separate AgSS layout-normalization panel.

    This section is additive.  It never changes the raw extraction, the
    official quality report, the harmonization mappings, or fusion configs.
    """
    with card("ext_agss_norm"):
        card_title(
            "7. AgSS Layout Normalization",
            "A separate, layout-aware reading of the core AgSS crop tables. "
            "Raw extraction and the official quality report above stay unchanged.",
            badge("agss_normalizer.py", "ok"),
        )
        st.caption(
            "Looking for quality assessment? It is section 6, directly above "
            "this card. It assesses the raw extraction. This section is a "
            "separate normalized reading and does not replace it."
        )

        doc_id = selected_doc["id"]
        existing_extraction, _ = extractor.load_extraction(doc_id)
        if existing_extraction is None:
            st.markdown(
                placeholder(
                    "Run extraction on this AgSS PDF before normalizing its "
                    "printed crop-table layout."
                ),
                unsafe_allow_html=True,
            )
            return

        raw_report, raw_error = quality.load_quality_report(doc_id)
        if raw_error:
            st.warning("Could not load the raw quality report: " + raw_error)
        existing_report, load_error = agss_normalizer.load_normalization_report(
            doc_id
        )
        if load_error:
            st.error("Could not load the normalization report: " + load_error)

        report = st.session_state.get(
            "_agss_norm_result_" + doc_id, existing_report
        )

        raw_completeness = None
        raw_status = None
        if raw_report:
            raw_indicators = raw_report.get("quality_indicators", {}) or {}
            raw_completeness = raw_indicators.get("completeness_pct")
            raw_status = raw_report.get("overall_status")

        norm_summary = (report or {}).get("summary", {}) or {}
        norm_completeness = norm_summary.get("core_completeness_pct")
        norm_done = norm_summary.get("core_tables_normalized")
        norm_detected = norm_summary.get("core_tables_detected")

        col_raw, col_norm, col_tables = st.columns(3)
        col_raw.metric(
            "Raw-grid completeness",
            (
                str(raw_completeness) + " %"
                if raw_completeness is not None
                else "N/A"
            ),
        )
        col_norm.metric(
            "Normalized core completeness",
            (
                str(norm_completeness) + " %"
                if norm_completeness is not None
                else "Not run"
            ),
        )
        col_tables.metric(
            "Core tables normalized",
            (
                str(norm_done) + " / " + str(norm_detected)
                if norm_done is not None
                else "0 / 0"
            ),
        )
        st.caption(
            "These are two different measures. The raw-grid figure is the "
            "official generic-extraction quality result. The normalized figure "
            "covers only the core crop-table value cells after layout-aware "
            "reading; appendices, forms and summary tables are excluded. It is "
            "not a replacement quality verdict."
        )

        button_label = (
            "Re-run AgSS layout normalization"
            if report is not None
            else "Run AgSS layout normalization"
        )
        if st.button(
            button_label,
            key="agss_norm_run_btn_" + doc_id,
            type="primary",
            help=(
                "Reads the printed AgSS crop-table rows and writes a separate "
                "normalized/ folder. Raw extraction is not modified."
            ),
        ):
            try:
                with st.spinner(
                    "Reading AgSS printed crop-table layout for "
                    + selected_doc["name"]
                    + "…"
                ):
                    result = agss_normalizer.normalize_document(selected_doc)
                st.session_state["_agss_norm_result_" + doc_id] = result
                log_event(
                    "AGSS_NORMALIZE",
                    selected_doc["name"]
                    + ": "
                    + str(result.get("summary", {}).get(
                        "core_tables_normalized", 0
                    ))
                    + " core tables normalized",
                )
                flash(
                    "OK",
                    selected_doc["name"]
                    + " layout normalization: "
                    + str(result.get("summary", {}).get(
                        "core_completeness_pct", "N/A"
                    ))
                    + "% core-table completeness",
                )
                st.rerun()
            except Exception as exc:
                st.error("AgSS normalization failed: " + str(exc))

        if report is None:
            st.caption(
                "No normalized output yet. The raw extraction and quality "
                "report above are still available and unchanged."
            )
            return

        status = str(report.get("status", "unknown"))
        status_kind = {
            "completed": "ok",
            "completed_with_warnings": "warn",
            "no_core_tables": "warn",
            "failed": "err",
        }.get(status, "info")
        st.markdown(
            "**Normalization status:** " + badge(status, status_kind),
            unsafe_allow_html=True,
        )

        if raw_status:
            st.caption(
                "Official raw quality status remains: "
                + str(raw_status)
                + (
                    " (" + str(raw_completeness) + " % completeness)"
                    if raw_completeness is not None
                    else ""
                )
                + ". Normalization did not modify it."
            )

        st.caption(
            "Core crop rows: "
            + str(norm_summary.get("core_rows", 0))
            + "  ·  Value cells: "
            + str(norm_summary.get("core_value_cells", 0))
            + "  ·  Missing cells: "
            + str(norm_summary.get("core_missing_cells", 0))
        )

        by_kind = norm_summary.get("pages_by_kind", {}) or {}
        st.caption(
            "Page classification: "
            + "core 4-column = "
            + str(by_kind.get(agss_normalizer.KIND_CORE_4COL, 0))
            + ", core 6-column = "
            + str(by_kind.get(agss_normalizer.KIND_CORE_6COL, 0))
            + ", summary tables = "
            + str(by_kind.get(agss_normalizer.KIND_SUMMARY, 0))
            + ", appendices/forms = "
            + str(by_kind.get(agss_normalizer.KIND_APPENDIX, 0))
            + ". Only core crop tables are normalized."
        )

        warnings_list = report.get("warnings", []) or []
        if warnings_list:
            with st.expander(
                "Normalization warnings (" + str(len(warnings_list)) + ")"
            ):
                for warning in warnings_list:
                    st.write("- " + str(warning))

        tables = report.get("tables", []) or []
        if tables:
            with st.expander(
                "Normalized table results (" + str(len(tables)) + ")"
            ):
                table_rows = [
                    {
                        "Page": table.get("page_number"),
                        "Kind": table.get("kind_label", table.get("kind", "")),
                        "Region": table.get("region", ""),
                        "Rows": table.get("row_count", 0),
                        "Value columns": table.get("value_column_count", 0),
                        "Completeness": (
                            str(table.get("completeness_pct")) + " %"
                            if table.get("completeness_pct") is not None
                            else "N/A"
                        ),
                        "Missing cells": table.get("missing_cells", 0),
                    }
                    for table in tables
                ]
                st.dataframe(pd.DataFrame(table_rows), hide_index=True)

            table_options = {
                table["page_number"]: table for table in tables
            }
            selected_page = st.selectbox(
                "Preview a normalized table",
                list(table_options),
                format_func=lambda number, t=table_options: (
                    "Page "
                    + str(number)
                    + " · "
                    + str(t[number].get("region", ""))
                    + " · "
                    + str(t[number].get("row_count", 0))
                    + " rows"
                ),
                key="agss_norm_table_preview_" + doc_id,
            )
            selected_table = table_options[selected_page]
            csv_path = selected_table.get("csv_path", "")
            if csv_path and os.path.isfile(csv_path):
                try:
                    frame = pd.read_csv(
                        csv_path,
                        dtype=str,
                        keep_default_na=False,
                    )
                    st.dataframe(frame.head(50), hide_index=True)
                    if len(frame) > 50:
                        st.caption(
                            "Showing the first 50 rows. Download the CSV for "
                            "the complete normalized table."
                        )
                except Exception as exc:
                    st.warning("Could not preview normalized table: " + str(exc))
                download_extraction_file(
                    "Download selected normalized table (CSV)",
                    csv_path,
                    "dl_agss_norm_table_" + doc_id,
                    "text/csv",
                )

        not_normalized = report.get("not_normalized_pages", []) or []
        if not_normalized:
            with st.expander(
                "Pages left in raw extraction ("
                + str(len(not_normalized))
                + ")"
            ):
                st.caption(
                    "These pages are not forced into the core crop schema. "
                    "Their raw extraction remains available in section 3 and "
                    "in the extraction table index."
                )
                st.dataframe(
                    pd.DataFrame([
                        {
                            "Page": page.get("page_number"),
                            "Classification": page.get(
                                "kind_label", page.get("kind", "")
                            ),
                            "Reason": page.get("reason", ""),
                        }
                        for page in not_normalized
                    ]),
                    hide_index=True,
                )

        outputs = report.get("outputs", {}) or {}
        st.write("")
        download_extraction_file(
            "Download AgSS normalization report (JSON)",
            outputs.get("report_json", ""),
            "dl_agss_norm_report_" + doc_id,
            "application/json",
        )
        download_extraction_file(
            "Download normalized table index (CSV)",
            outputs.get("tables_index_csv", ""),
            "dl_agss_norm_index_" + doc_id,
            "text/csv",
        )
        download_extraction_file(
            "Download normalization summary (TXT)",
            outputs.get("summary_txt", ""),
            "dl_agss_norm_summary_" + doc_id,
            "text/plain",
        )


def _download_quality_file(label, path, key, mime):
    """Render a quality-report download button if the file exists."""
    if not path or not os.path.isfile(path):
        return
    try:
        with open(path, "rb") as fh:
            data = fh.read()
        st.download_button(
            label,
            data=data,
            file_name=os.path.basename(path),
            mime=mime,
            key=key,
        )
    except OSError:
        pass


# =====================================================================
