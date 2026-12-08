from ui.common import *
from ui.documents import render_manifest_card
from ui.extraction import download_extraction_file

# SCREEN: RESULTS
# =====================================================================
def page_results():
    page_header(
        "Results and Export",
        "Inspect, analyze, export, or remove saved fused datasets.",
    )
    render_workflow_selector()
    f_state = fusion_progress()
    reports = [
        item for item in f_state["fused"]
        if config_matches_workflow({
            "config": (item.get("report") or {}).get("config"),
            "source_hashes": (item.get("report") or {}).get("source_hashes"),
        })
    ]
    if not reports:
        if f_state["failed"] or f_state["errors"]:
            st.warning(
                "Some saved fusion report directories are unreadable or did "
                "not complete successfully. They are not shown as fused "
                "datasets."
            )
        with card("res_empty"):
            card_title(
                "Fused datasets",
                "The Results screen only displays real datasets saved under "
                "data/fused/.",
                badge("No outputs", "lock"),
            )
            st.markdown(
                empty_state(
                    "📭",
                    "No fused dataset exists",
                    "No fusion configuration has been validated and authorized, "
                    "so there is nothing to preview or download. The earlier "
                    "demonstration table has been removed to avoid presenting "
                    "fabricated data as a result.",
                ),
                unsafe_allow_html=True,
            )
            st.caption(
                "Current real-data limitation: AgSS has no verified extraction "
                "or documented CPI-AgSS mapping, and the March CPI harmonized "
                "tables contain month-only rows with blank period keys. No real "
                "fusion is authorized or claimed. Technical fusion tests use "
                "clearly labelled synthetic fixtures only."
            )
            st.caption(
                "A future configuration must be placed in config/fusion/ and "
                "reviewed on the Approval screen."
            )
    else:
        labels = []
        for item in reports:
            report = item.get("report") or {}
            status = report.get("status") or ("Unreadable" if item.get("error") else "Unknown")
            ds_list = config_datasets({
                "config": report.get("config"),
                "source_hashes": report.get("source_hashes"),
            })
            if len(ds_list) > 1:
                tag = "[Cross-Survey: " + " + ".join(ds_list) + "] "
            elif len(ds_list) == 1:
                tag = "[Same-Survey: " + ds_list[0] + "] "
            else:
                tag = ""
            labels.append(tag + str(item.get("fusion_id")) + " · " + str(status))
        sel_col, del_col = st.columns([3.5, 1.5])
        selected_index = sel_col.selectbox(
            "Saved fused dataset",
            list(range(len(reports))),
            format_func=lambda index: labels[index],
            key="fusion_result_select",
        )
        selected = reports[selected_index]
        fid_str = str(selected.get("fusion_id") or "")
        with del_col:
            confirm_del_res = st.checkbox(
                "Confirm delete",
                value=False,
                key="del_res_confirm_" + fid_str,
            )
            if st.button(
                "Delete result",
                disabled=not (confirm_del_res and fid_str),
                key="del_res_btn_" + fid_str,
            ):
                import shutil
                out_dir_str = str(((selected.get("report") or {}).get("outputs") or {}).get("output_dir") or "")
                target_dir = pathlib.Path(out_dir_str) if out_dir_str else (pathlib.Path(fusion.DEFAULT_FUSED_DIR) / fid_str)
                try:
                    if target_dir.is_dir():
                        shutil.rmtree(target_dir, ignore_errors=True)
                    log_event("FUSION_DELETE", "Deleted fused result: " + fid_str)
                    flash("OK", "Deleted fused result " + fid_str + ".")
                except OSError as exc:
                    flash("ERROR", "Could not delete fused result: " + str(exc))
                st.rerun()
        report = selected.get("report")
        if selected.get("error"):
            st.error("Could not read saved fusion report: " + str(selected["error"]))
        elif not isinstance(report, dict):
            st.error("The saved fusion report is missing or unreadable.")
        else:
            status = report.get("status", "")
            status_kind = "ok" if status == fusion.STATUS_FUSED else "err"
            summary = report.get("summary", {})
            config = report.get("config", {})
            with card("res_summary"):
                card_title(
                    "Fusion summary",
                    str(config.get("name") or report.get("fusion_id") or ""),
                    badge(status, status_kind),
                )
                m1, m2, m3, m4 = st.columns(4)
                m1.metric("Output rows", summary.get("output_rows", 0))
                m2.metric("Source rows", summary.get("source_rows", 0))
                m3.metric("Lineage rows", summary.get("lineage_rows", 0))
                m4.metric(
                    "Unmatched (L/R)",
                    str(summary.get("unmatched_left", 0))
                    + " / "
                    + str(summary.get("unmatched_right", 0)),
                )
                st.caption(
                    "Operation: "
                    + str(report.get("operation", ""))
                    + " · Config version: "
                    + str(config.get("version", ""))
                    + " · Engine version: "
                    + str(report.get("fusion_version", ""))
                    + " · Output SHA-256: "
                    + str(report.get("output_sha256", ""))[:16]
                )
                st.caption(
                    "Configuration: "
                    + str(config.get("path", ""))
                    + " · Config SHA-256: "
                    + str(config.get("sha256", ""))[:16]
                )
                if summary.get("row_multiplication"):
                    st.error(
                        "The saved report flags row multiplication. Do not use "
                        "this output without investigation."
                    )

            outputs = report.get("outputs", {})
            dataset_path = outputs.get("fused_dataset_csv", "")
            tab_data, tab_analysis, tab_audit = st.tabs([
                "Data & Download",
                "Data Analysis & Charts",
                "Audit & Provenance",
            ])
            full_df = None
            with tab_data:
                if dataset_path and os.path.isfile(dataset_path):
                    try:
                        def _clean_for_excel(df_in):
                            df_out = df_in.copy()
                            repl = {
                                "read and Cereals": "Bread and Cereals",
                                "Major Food and Non-Alcoholic Bever- ge components": "Major Food & Non-Alcoholic Beverages",
                            }
                            for col in df_out.columns:
                                df_out[col] = df_out[col].map(
                                    lambda v: "" if pd.isna(v) else repl.get(" ".join(str(v).split()), " ".join(str(v).split()))
                                )
                            return df_out

                        frame = pd.read_csv(dataset_path, dtype=str, nrows=100)
                        tech_base = set(fusion.BASE_JOIN_COLUMNS) | set(fusion.BASE_APPEND_COLUMNS)
                        clean_cols = [
                            c for c in frame.columns
                            if c not in tech_base and "__" not in str(c)
                        ]
                        show_tech_res = st.checkbox(
                            "Show technical & provenance columns",
                            value=False,
                            key="res_show_tech_" + str(selected.get("fusion_id")),
                        )
                        shown_frame = frame if show_tech_res else _clean_for_excel(frame[clean_cols] if clean_cols else frame)
                        st.dataframe(shown_frame, hide_index=True)
                        st.caption(
                            "Preview rows: "
                            + str(len(shown_frame))
                            + " · Columns shown: "
                            + str(len(shown_frame.columns))
                            + " (of " + str(len(frame.columns)) + " total)."
                        )
                        if clean_cols:
                            full_df = _clean_for_excel(pd.read_csv(dataset_path, dtype=str)[clean_cols])
                            clean_csv_bytes = full_df.to_csv(index=False).encode("utf-8-sig")
                            st.download_button(
                                "Download clean data (CSV)",
                                data=clean_csv_bytes,
                                file_name=str(selected.get("fusion_id")) + "_clean.csv",
                                mime="text/csv",
                                key="dl_clean_fused_" + str(selected.get("fusion_id")),
                                type="primary",
                            )
                    except (OSError, ValueError, pd.errors.ParserError) as exc:
                        st.error("Could not preview fused_dataset.csv: " + str(exc))
                else:
                    st.warning("The saved fused_dataset.csv is missing; no preview is available.")

            with tab_analysis:
                if full_df is None:
                    st.info("No numeric dataset columns available to chart.")
                elif {"region", "commodity", "production_quintals", "cpi_basket_item"}.issubset(full_df.columns):
                    with st.container():
                                    ana_df = full_df.copy()
                                    for num_col in ("area_hectares", "production_quintals", "yield_quintals_per_hectare", "national_cpi_weight_pct", "national_cpi_yoy_pct", "national_cpi_mom_pct"):
                                        if num_col in ana_df.columns:
                                            ana_df[num_col] = pd.to_numeric(ana_df[num_col], errors="coerce")

                                    # Exclude aggregate rows ('Grain Crops', 'Cereals', 'Pulses') when summing individual crops if needed,
                                    # or summarize by CPI basket item cleanly using individual crops.
                                    agg_names = {"Grain Crops", "Cereals"}
                                    crop_only = ana_df[~ana_df["commodity"].isin(agg_names)].copy()
                                    if crop_only.empty:
                                        crop_only = ana_df

                                    # 1. Cross-Survey Basket Summary (only possible via Data Fusion!)
                                    if "national_cpi_yoy_pct" in ana_df.columns:
                                        basket_summary = (
                                            crop_only.groupby("cpi_basket_item", dropna=True)
                                            .agg(
                                                AgSS_Crops=("commodity", lambda s: ", ".join(sorted({str(x) for x in s}))),
                                                Total_Production_Qt=("production_quintals", "sum"),
                                                CPI_Weight_Pct=("national_cpi_weight_pct", "first"),
                                                National_YoY_Inflation_Pct=("national_cpi_yoy_pct", "first"),
                                                National_MoM_Inflation_Pct=("national_cpi_mom_pct", "first"),
                                            )
                                            .reset_index()
                                            .rename(columns={"cpi_basket_item": "CPI Food Category"})
                                        )
                                        top_inf_row = basket_summary.sort_values("National_YoY_Inflation_Pct", ascending=False).iloc[0]
                                        top_prod_row = crop_only.groupby("region")["production_quintals"].sum().sort_values(ascending=False)
                                        k1, k2, k3 = st.columns(3)
                                        k1.metric("Regions Analyzed", str(crop_only["region"].nunique()))
                                        k2.metric("Top Supply Region", str(top_prod_row.index[0]) if not top_prod_row.empty else "-")
                                        k3.metric(
                                            "Highest Inflation Group",
                                            str(top_inf_row["CPI Food Category"])[:22],
                                            f"{top_inf_row['National_YoY_Inflation_Pct']:.1f}% YoY",
                                        )
                                        st.markdown("**1. Farm Supply vs. Retail Inflation (by CPI Food Group)**")
                                        st.dataframe(basket_summary, hide_index=True)
                                        st.download_button(
                                            "Download Cross-Survey Analysis (CSV)",
                                            data=basket_summary.to_csv(index=False).encode("utf-8-sig"),
                                            file_name=str(selected.get("fusion_id")) + "_analysis.csv",
                                            mime="text/csv",
                                            key="dl_ana_" + str(selected.get("fusion_id")),
                                        )

                                    # 2. Regional Supply Concentration & Share (%)
                                    st.write("")
                                    st.markdown("**2. Regional Production Share (%) & CPI Impact**")
                                    commodities = sorted({str(x) for x in ana_df["commodity"].dropna() if str(x).strip()})
                                    if commodities:
                                        default_idx = commodities.index("Teff") if "Teff" in commodities else 0
                                        chosen_crop = st.selectbox(
                                            "Select crop to inspect regional share & linked CPI inflation",
                                            commodities,
                                            index=default_idx,
                                            key="res_chart_crop_" + str(selected.get("fusion_id")),
                                        )
                                        sub_df = ana_df[ana_df["commodity"] == chosen_crop].dropna(subset=["production_quintals"]).copy()
                                        if not sub_df.empty:
                                            total_qt = sub_df["production_quintals"].sum()
                                            sub_df["Share (%)"] = (sub_df["production_quintals"] / total_qt * 100.0).round(2) if total_qt else 0.0
                                            sub_df = sub_df.sort_values("production_quintals", ascending=False)
                                            show_cols = ["region", "production_quintals", "Share (%)", "yield_quintals_per_hectare", "cpi_basket_item"]
                                            if "national_cpi_yoy_pct" in sub_df.columns:
                                                show_cols.append("national_cpi_yoy_pct")
                                            st.dataframe(sub_df[[c for c in show_cols if c in sub_df.columns]], hide_index=True)
                                            st.bar_chart(
                                                sub_df.set_index("region")["production_quintals"],
                                                x_label="Ethiopian Region",
                                                y_label="Production (Quintals)",
                                                color="#2659AC",
                                            )
                                        else:
                                            st.caption("No numeric production values for " + chosen_crop + ".")
                elif "overall_cpi_index" in full_df.columns:
                                    chart_df = full_df.copy()
                                    chart_df["overall_cpi_index"] = pd.to_numeric(chart_df["overall_cpi_index"], errors="coerce")
                                    if "overall_inflation_12m_average" in chart_df.columns:
                                        chart_df["overall_inflation_12m_average"] = pd.to_numeric(chart_df["overall_inflation_12m_average"], errors="coerce")
                                    chart_df = chart_df.dropna(subset=["overall_cpi_index"])
                                    if not chart_df.empty:
                                        c1, c2, c3 = st.columns(3)
                                        c1.metric("Min CPI Index", f"{chart_df['overall_cpi_index'].min():.1f}")
                                        c2.metric("Mean CPI Index", f"{chart_df['overall_cpi_index'].mean():.1f}")
                                        c3.metric("Max CPI Index", f"{chart_df['overall_cpi_index'].max():.1f}")
                                        month_col = "source_month" if "source_month" in chart_df.columns else ("original::Month" if "original::Month" in chart_df.columns else None)
                                        if month_col:
                                            plot_df = chart_df[[month_col, "overall_cpi_index"]].rename(columns={month_col: "Month"}).set_index("Month")
                                            plot_series = plot_df["overall_cpi_index"]
                                        else:
                                            plot_series = chart_df["overall_cpi_index"]
                                        st.line_chart(
                                            plot_series,
                                            x_label="Reporting Month",
                                            y_label="Overall CPI Index (Points)",
                                            color="#099E42",
                                        )
                else:
                    st.info("This fused dataset does not have recognized CPI or AgSS chart columns yet.")

            with tab_audit:
                left, right = st.columns([3, 2])
            with left:
                with st.expander("Source lineage & audit trail", expanded=False):
                    card_title(
                        "Source lineage",
                        "One row per contributing source record, including "
                        "unmatched-side markers.",
                        badge("Lineage", "info"),
                    )
                    lineage_path = outputs.get("source_lineage_csv", "")
                    if lineage_path and os.path.isfile(lineage_path):
                        try:
                            lineage = pd.read_csv(lineage_path, dtype=str)
                            st.dataframe(lineage, hide_index=True)
                            st.caption(
                                "Lineage rows: " + str(len(lineage))
                                + " · Columns: " + str(len(lineage.columns))
                            )
                        except (OSError, ValueError, pd.errors.ParserError) as exc:
                            st.error("Could not preview source_lineage.csv: " + str(exc))
                    else:
                        st.warning("source_lineage.csv is missing.")
                st.write("")
                with st.expander("Source documents and hashes", expanded=False):
                    card_title("Source documents and hashes")
                    source_rows = []
                    for item in report.get("source_hashes", []):
                        source_rows.append({
                            "Source": item.get("source_id", ""),
                            "Document": item.get("document_id", ""),
                            "Table profile": item.get("table_profile", ""),
                            "Mapping version": item.get("mapping_version", ""),
                            "Harmonized CSV SHA-256": str(item.get("sha256", ""))[:16],
                        })
                    if source_rows:
                        st.dataframe(pd.DataFrame(source_rows), hide_index=True)
                    else:
                        st.caption("No source hash records are present.")
            with right:
                with st.expander("Validation summary", expanded=False):
                    card_title(
                        "Validation summary",
                        "The validation report was written with this fusion.",
                        badge(
                            str(report.get("validation_summary", {}).get(
                                "overall_status", "Unknown"
                            )),
                            "ok"
                            if report.get("validation_summary", {}).get(
                                "overall_status"
                            ) == validator.STATUS_VALID
                            else "warn",
                        ),
                    )
                    validation_path = outputs.get("validation_report_json", "")
                    validation_payload = report.get("validation")
                    if validation_path and os.path.isfile(validation_path):
                        try:
                            validation_payload = json.loads(
                                pathlib.Path(validation_path).read_text(encoding="utf-8")
                            )
                        except (OSError, ValueError) as exc:
                            st.warning("Could not read validation_report.json: " + str(exc))
                    if isinstance(validation_payload, dict):
                        v_summary = validation_payload.get("summary", {})
                        st.metric("Errors", v_summary.get("errors", 0))
                        st.metric("Warnings", v_summary.get("warnings", 0))
                        for message in validation_payload.get("errors", [])[:8]:
                            st.error(str(message))
                        for message in validation_payload.get("warnings", [])[:8]:
                            st.warning(str(message))
                        checks = validation_payload.get("checks", [])
                        if checks:
                            with st.expander(
                                "Validation checks (" + str(len(checks)) + ")"
                            ):
                                check_rows = [{
                                    "Severity": item.get("severity", ""),
                                    "Category": item.get("category", ""),
                                    "Source": item.get("source_id", ""),
                                    "Column": item.get("column", ""),
                                    "Message": item.get("message", ""),
                                } for item in checks]
                                st.dataframe(pd.DataFrame(check_rows), hide_index=True)
                    else:
                        st.caption("No validation details are available.")

            st.write("")
            with card("res_downloads"):
                card_title(
                    "Downloads",
                    "Actual files from this saved fusion only.",
                    badge("Saved files", "ok"),
                )
                download_cols = st.columns(3)
                with download_cols[0]:
                    download_extraction_file(
                        "Download fused_dataset.csv",
                        outputs.get("fused_dataset_csv", ""),
                        "dl_fused_dataset_" + str(selected.get("fusion_id")),
                        "text/csv",
                    )
                    download_extraction_file(
                        "Download source_lineage.csv",
                        outputs.get("source_lineage_csv", ""),
                        "dl_lineage_" + str(selected.get("fusion_id")),
                        "text/csv",
                    )
                with download_cols[1]:
                    download_extraction_file(
                        "Download fusion_report.json",
                        outputs.get("fusion_report_json", ""),
                        "dl_fusion_report_" + str(selected.get("fusion_id")),
                        "application/json",
                    )
                    download_extraction_file(
                        "Download validation_report.json",
                        outputs.get("validation_report_json", ""),
                        "dl_validation_report_" + str(selected.get("fusion_id")),
                        "application/json",
                    )
                with download_cols[2]:
                    download_extraction_file(
                        "Download fusion_summary.txt",
                        outputs.get("fusion_summary_txt", ""),
                        "dl_fusion_summary_" + str(selected.get("fusion_id")),
                        "text/plain",
                    )

    st.write("")
    with card("res_plog"):
        card_title(
            "Processing log",
            "Session activity log. Fused outputs are stored on disk, not only "
            "in this log.",
            badge("Session log", "info"),
        )
        log_frame = pd.DataFrame(st.session_state.activity_log)
        st.download_button(
            "Download session log (CSV)",
            data=log_frame.to_csv(index=False),
            file_name="ess_session_activity_log.csv",
            mime="text/csv",
            key="dl_log",
        )

    st.write("")
    render_manifest_card("results")


# =====================================================================
