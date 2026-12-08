from ui.common import *

# SCREEN: APPROVAL
# =====================================================================
def page_approval():
    page_header(
        "Human Review and Authorization",
        "Every fusion must be reviewed and approved by an economist.",
    )
    render_workflow_selector()
    documents = filtered_docs()
    n_manual = len([d for d in documents if d["method"] == "Manual upload"])
    n_untagged = len([d for d in documents if d["year"] is None])
    extracted = len(
        [d for d in documents if d.get("status") in ("extracted", "extracted_with_warnings")]
    )
    total = len(documents)
    f_state = fusion_progress()

    selected_descriptor = None
    selected_config = None
    validation = None
    filtered_configs = []
    with card("app_fusion"):
        if not f_state["configs"]:
            card_title(
                "Fusion configuration and validation",
                "No fusion can be validated or authorized until a configuration "
                "is supplied.",
                badge("Locked", "lock"),
            )
            st.info(
                "No fusion configuration is present in config/fusion/. The "
                "validation and fusion engines are implemented, but this "
                "installation does not contain a compatible real fusion."
            )
            st.caption(
                "The March EFY2017 CPI publication has harmonized tables, but "
                "AgSS has no verified extraction or documented "
                "classification/unit/geography/period bridge. Several March CPI "
                "rows also have month-only periods with blank period keys. A real "
                "CPI-AgSS fusion is therefore not authorized."
            )
            st.caption(
                "A future documented configuration can be reviewed using "
                "config/fusion/README.md. It must name its sources, tables, join "
                "keys, join type, expected cardinality and output schema."
            )
        else:
            wf_mode = st.session_state.get("workflow_mode", "All")
            if wf_mode == "All":
                scope_choice = st.radio(
                    "Fusion type",
                    [
                        "All",
                        "Same-Survey Fusion (Single Survey)",
                        "Cross-Survey Fusion (Multiple Surveys)",
                    ],
                    horizontal=True,
                    key="fusion_scope_filter",
                    help=(
                        "Choose whether to review same-survey fusion (e.g. CPI + CPI) "
                        "or cross-survey fusion (e.g. AgSS + CPI)."
                    ),
                )
            else:
                scope_choice = workflow_focus_label()
            filtered_configs = []
            for item in f_state["configs"]:
                if not config_matches_workflow(item):
                    continue
                ds_list = config_datasets(item)
                is_cross = len(ds_list) > 1
                if wf_mode == "All":
                    if scope_choice.startswith("Same-Survey") and is_cross:
                        continue
                    if scope_choice.startswith("Cross-Survey") and not is_cross:
                        continue
                filtered_configs.append(item)

            if not filtered_configs:
                st.info(
                    "No saved configuration matches '" + scope_choice
                    + "'. Switch to 'All' or add a configuration in config/fusion/."
                )
            else:
                labels = []
                for index, item in enumerate(filtered_configs):
                    ds_list = config_datasets(item)
                    if len(ds_list) > 1:
                        scope_tag = "[Cross-Survey: " + " + ".join(ds_list) + "] "
                    elif len(ds_list) == 1:
                        scope_tag = "[Same-Survey: " + ds_list[0] + "] "
                    else:
                        scope_tag = ""
                    title = item.get("name") or item.get("filename") or ("config_" + str(index + 1) + ".json")
                    fname = item.get("filename") or ""
                    fid = str((item.get("config") or {}).get("fusion_id") or "")
                    saved_rep, _ = fusion.load_fusion_report(fid) if fid else (None, None)
                    if saved_rep and saved_rep.get("status") == fusion.STATUS_FUSED:
                        n_out = (saved_rep.get("summary") or {}).get("output_rows", 0)
                        done_tag = " [✅ Fused · " + str(n_out) + " rows]"
                    else:
                        done_tag = " [⏳ Not fused]"
                    label = scope_tag + str(title) + done_tag
                    if fname and fname != title:
                        label += " (" + fname + ")"
                    if item.get("errors"):
                        label += " (invalid)"
                    labels.append(label)
                sel_col, del_col = st.columns([3.5, 1.5])
                selected_index = sel_col.selectbox(
                    "Fusion configuration",
                    list(range(len(filtered_configs))),
                    format_func=lambda index: labels[index],
                    key="fusion_config_select",
                    help=(
                        "Configurations are read from config/fusion/. The engine "
                        "never infers join keys from matching column names."
                    ),
                )
                selected_descriptor = filtered_configs[selected_index]
                cfg_path_str = selected_descriptor.get("path") or ""
                with del_col:
                    confirm_del_cfg = st.checkbox(
                        "Confirm delete",
                        value=False,
                        key="del_cfg_confirm_" + str(selected_descriptor.get("filename") or selected_index),
                    )
                    if st.button(
                        "Delete config",
                        disabled=not (confirm_del_cfg and cfg_path_str and os.path.isfile(cfg_path_str)),
                        key="del_cfg_btn_" + str(selected_descriptor.get("filename") or selected_index),
                    ):
                        try:
                            os.remove(cfg_path_str)
                            log_event("CONFIG_DELETE", "Deleted fusion config: " + str(selected_descriptor.get("filename")))
                            flash("OK", "Deleted config " + str(selected_descriptor.get("filename")) + ".")
                        except OSError as exc:
                            flash("ERROR", "Could not delete config: " + str(exc))
                        st.rerun()
                selected_config = selected_descriptor.get("config")
                if selected_config is not None:
                    validation = safe_fusion_validation(selected_config, documents)
                status = (
                    validation.get("overall_status", validator.STATUS_INVALID)
                    if validation is not None
                    else validator.STATUS_INVALID
                )
                status_kind = {
                    validator.STATUS_VALID: "ok",
                    validator.STATUS_VALID_WITH_WARNINGS: "warn",
                    validator.STATUS_INVALID: "err",
                }.get(status, "err")
                card_title(
                    "Fusion configuration and validation",
                    str(selected_descriptor.get("name") or "Unnamed configuration")
                    + " · "
                    + str(selected_descriptor.get("operation") or "unknown operation")
                    + " · version "
                    + str(selected_descriptor.get("version") or "unknown"),
                    badge(status, status_kind),
                )
                sel_fid = str((selected_config or {}).get("fusion_id") or "")
                sel_saved, _ = fusion.load_fusion_report(sel_fid) if sel_fid else (None, None)
                if sel_saved and sel_saved.get("status") == fusion.STATUS_FUSED:
                    n_rows = (sel_saved.get("summary") or {}).get("output_rows", 0)
                    st.success(
                        "✅ Already Fused: " + str(n_rows) + " row(s) saved under data/fused/"
                        + sel_fid + "/ (finished " + str(sel_saved.get("finished_at", ""))[:19]
                        + "). View in Results or re-authorize below to refresh."
                    )
                else:
                    st.info("⏳ Not fused yet. Review checks and click Authorize Fusion below to run.")
                if selected_descriptor.get("errors"):
                    st.error("The configuration file is not valid.")
                    for message in selected_descriptor["errors"]:
                        st.write("• " + str(message))
            if validation is not None:
                summary = validation.get("summary", {})
                m1, m2, m3, m4, m5 = st.columns(5)
                m1.metric("Sources", summary.get("sources", 0))
                m2.metric("Source rows", summary.get("source_rows", 0))
                m3.metric("Expected output rows", summary.get("expected_output_rows", 0))
                m4.metric("Errors", summary.get("errors", 0))
                m5.metric("Warnings", summary.get("warnings", 0))
                datasets = fusion_selected_datasets(selected_config)
                bridge = selected_config.get("compatibility", {}).get(
                    "cross_dataset_bridge", {}
                )
                if len(datasets) > 1:
                    if isinstance(bridge, dict) and bridge.get("available"):
                        st.warning(
                            "Cross-dataset bridge declared: "
                            + str(bridge.get("bridge_id", "missing id"))
                            + " (economist review required)."
                        )
                    else:
                        st.error(
                            "Cross-dataset fusion is rejected: sources use "
                            + ", ".join(datasets)
                            + " and no documented bridge is declared."
                        )
                else:
                    st.caption(
                        "Source compatibility: same dataset ("
                        + (datasets[0] if datasets else "unknown")
                        + "); cross-dataset bridge not required."
                    )
                if validation.get("errors"):
                    st.error(
                        "Validation rejected this fusion. Authorization is "
                        "disabled until every error is resolved."
                    )
                    for message in validation["errors"][:12]:
                        st.write("• " + str(message))
                elif validation.get("warnings"):
                    st.warning(
                        "Validation passed with " + str(len(validation["warnings"]))
                        + " warning(s). Ready for reviewer authorization below."
                    )
                else:
                    st.success(
                        "All prerequisite, schema, key, cardinality and provenance checks passed."
                    )
                with st.expander("Validation details & tables", expanded=False):
                    if validation.get("prerequisites"):
                        prereq_rows = []
                        for item in validation["prerequisites"]:
                            prereq_rows.append({
                                "Source": item.get("source_id", ""),
                                "Document": item.get("document_id", ""),
                                "Extraction": "Yes" if item.get("extraction") else "No",
                                "Quality": "Yes" if item.get("quality") else "No",
                                "Harmonization": "Yes" if item.get("harmonization") else "No",
                                "Harmonized table": "Yes" if item.get("harmonized_table") else "No",
                            })
                        st.dataframe(pd.DataFrame(prereq_rows), hide_index=True)
                    source_rows = []
                    for item in validation.get("sources", []):
                        source_rows.append({
                            "Source": item.get("source_id", ""),
                            "File": item.get("filename", ""),
                            "Dataset": item.get("dataset", ""),
                            "Table profile": item.get("table_profile", ""),
                            "Rows": item.get("row_count", 0),
                            "Quality": item.get("quality_status", ""),
                            "Harmonization": item.get("harmonization_status", ""),
                            "Schema/key status": item.get("status", ""),
                        })
                    if source_rows:
                        st.dataframe(pd.DataFrame(source_rows), hide_index=True)
                    relationship = validation.get("relationship_validation", {})
                    if selected_config.get("operation") == "join":
                        keys = [
                            str(key.get("name")) + " (" + str(key.get("left"))
                            + " = " + str(key.get("right")) + ")"
                            for key in selected_config.get("join_keys", [])
                        ]
                        compatibility_rows = [{
                            "Operation": "join",
                            "Join type": relationship.get("join_type", selected_config.get("join_type", "")),
                            "Join keys": ", ".join(keys) or "not configured",
                            "Expected cardinality": relationship.get(
                                "expected_cardinality",
                                selected_config.get("expected_cardinality", ""),
                            ),
                            "Expected rows": relationship.get("expected_output_rows", ""),
                            "Unmatched left": relationship.get("unmatched_left", ""),
                            "Unmatched right": relationship.get("unmatched_right", ""),
                            "Row multiplication": relationship.get("row_multiplication", ""),
                        }]
                    else:
                        compatibility_rows = [{
                            "Operation": "append",
                            "Join type": "not applicable",
                            "Join keys": "not used",
                            "Expected cardinality": "append",
                            "Expected rows": relationship.get("expected_output_rows", ""),
                            "Unmatched left": "not applicable",
                            "Unmatched right": "not applicable",
                            "Row multiplication": "not applicable",
                        }]
                    st.dataframe(pd.DataFrame(compatibility_rows), hide_index=True)
                    if validation.get("warnings"):
                        st.markdown("**Warnings**")
                        for message in validation["warnings"][:12]:
                            st.write("• " + str(message))
                    checks = validation.get("checks", [])
                    if checks:
                        st.markdown("**All validation checks (" + str(len(checks)) + ")**")
                        check_rows = [{
                            "Severity": item.get("severity", ""),
                            "Category": item.get("category", ""),
                            "Source": item.get("source_id", ""),
                            "Column": item.get("column", ""),
                            "Message": item.get("message", ""),
                        } for item in checks]
                        st.dataframe(pd.DataFrame(check_rows), hide_index=True)
            elif selected_descriptor.get("errors"):
                st.caption("Fix the configuration errors above before validation can run.")

    st.write("")
    with card("app_status"):
        can_authorize = bool(
            selected_config is not None
            and validation is not None
            and validation.get("overall_status") in (
                validator.STATUS_VALID,
                validator.STATUS_VALID_WITH_WARNINGS,
            )
        )
        if not f_state["configs"]:
            card_title("Approval status", "", badge("Locked", "lock"))
            st.caption(
                "Authorization remains disabled because no fusion "
                "configuration is present. Validation cannot invent a "
                "statistical relationship or a CPI-AgSS bridge."
            )
            reviewed = False
            justified = False
            rev_name = ""
            rev_role = ""
        elif not can_authorize:
            card_title("Approval status", "", badge("Blocked", "err"))
            st.caption(
                "Authorization is disabled because validation found errors "
                "or no source tables could be resolved. Resolve the errors "
                "shown above; warnings alone still require explicit review."
            )
            with st.expander("What would unlock this?", expanded=False):
                st.markdown(
                    "- All configured source documents must be registered, extracted, quality-assessed, and harmonized.\n"
                    "- `output_schema` and `column_types` must match the source columns.\n"
                    "- Cross-survey joins must declare a documented bridge (`join_keys`) and pass cardinality checks.\n"
                    "- Fix every item listed under **Errors** above."
                )
            rev_name = ""
            rev_role = ""
            reviewed = False
            justified = False
        else:
            status_label = validation.get("overall_status", "")
            card_title(
                "Approval status",
                "Checks passed. A reviewer must confirm the statistical justification.",
                badge(status_label, "warn" if validation.get("warnings") else "ok"),
            )
            r_col1, r_col2 = st.columns(2)
            rev_name = r_col1.text_input(
                "Reviewer name (optional)",
                value="",
                placeholder="e.g. Abebe Kebede",
                key="approval_rev_name_" + str(selected_config.get("fusion_id", "")),
            )
            rev_role = r_col2.text_input(
                "Role / Title (optional)",
                value="",
                placeholder="e.g. Data Analyst / Intern",
                key="approval_rev_role_" + str(selected_config.get("fusion_id", "")),
            )
            reviewed = st.checkbox(
                "I reviewed the prerequisites, source compatibility and "
                "validation report.",
                key="approval_reviewed_" + str(selected_config.get("fusion_id", "")),
            )
            justified = st.checkbox(
                "I confirm that the configured join/append is statistically "
                "justified for the stated purpose.",
                key="approval_justified_" + str(selected_config.get("fusion_id", "")),
            )
            st.caption(
                "The fused output will be written only on authorization (recorded as a prototype sign-off, not official ESS authorization). "
                "A rejected operation writes no dataset."
            )
        authorize_disabled = not can_authorize or not reviewed or not justified
        authorize_help = (
            "Stays disabled until validation passes, the fusion is "
            "statistically justified, and an economist confirms the review."
        )
        if st.button(
            "Authorize Fusion",
            key="authorize_fusion",
            type="primary",
            disabled=authorize_disabled,
            help=authorize_help,
        ):
            prog = st.progress(10, text="10% · Preparing sources and validation...")
            try:
                prog.progress(45, text="45% · Running fusion engine...")
                result = fusion.fuse(
                    selected_config,
                    documents,
                    config_path=selected_descriptor.get("path"),
                    reviewer={"name": rev_name.strip(), "role": rev_role.strip()},
                )
                prog.progress(90, text="90% · Writing outputs and provenance...")
            except Exception as exc:  # pragma: no cover - defensive UI guard
                prog.empty()
                log_event("FUSION_ERROR", str(exc), "ERROR")
                flash("ERROR", "Fusion could not run: " + str(exc))
                st.rerun()
            if result.get("status") == fusion.STATUS_FUSED:
                prog.progress(100, text="100% · Fusion complete!")
                log_event(
                    "FUSION",
                    "Authorized and wrote fused output "
                    + str(result.get("fusion_id"))
                    + " ("
                    + str(result.get("summary", {}).get("output_rows", 0))
                    + " rows).",
                )
                flash(
                    "OK",
                    "Fusion authorized and saved under data/fused/"
                    + str(result.get("fusion_id")) + "/.",
                )
                st.rerun()
            else:
                prog.empty()
                details = result.get("errors") or [
                    "Fusion was rejected without a dataset."
                ]
                log_event(
                    "FUSION_REJECTED",
                    " ".join(str(item) for item in details[:2]),
                    "ERROR",
                )
                flash("ERROR", details[0])
                st.rerun()
        if selected_config is not None:
            saved, saved_error = fusion.load_fusion_report(
                selected_config.get("fusion_id", "")
            )
            if saved_error:
                st.caption("Saved fusion report error: " + str(saved_error))
            elif saved and saved.get("status") == fusion.STATUS_FUSED:
                st.caption(
                    "Saved fused dataset: "
                    + str(saved.get("summary", {}).get("output_rows", 0))
                    + " row(s); open Results for the preview and downloads."
                )

    st.write("")
    h_all = harmonization_progress(documents)
    ready_harm = [item for item in h_all["items"] if item.get("tables_matched", 0) > 0]
    with st.expander(
        f"Create New Fusion Config from Harmonized Documents ({len(ready_harm)} available)",
        expanded=not bool(filtered_configs),
    ):
        if len(ready_harm) < 2:
            st.info(
                "At least 2 harmonized documents (with matched tables) are needed to create a new fusion config. "
                "Go to Harmonization to harmonize more documents."
            )
        else:
            doc_map = {item["doc_id"]: item for item in ready_harm}
            picked_ids = st.multiselect(
                "Select 2 or more harmonized documents to fuse",
                options=list(doc_map.keys()),
                format_func=lambda did: (
                    f"{doc_map[did]['filename']} [{doc_map[did]['dataset']} · {did} · "
                    f"{doc_map[did]['tables_matched']} matched table(s)]"
                ),
                key="new_cfg_doc_ids",
            )
            if len(picked_ids) >= 2:
                picked_datasets = [doc_map[did]["dataset"] for did in picked_ids]
                is_same_survey = len(set(picked_datasets)) == 1

                _PROVENANCE_SKIP = {
                    "document_id", "original_filename", "dataset", "source_page",
                    "source_table", "source_global_table", "source_csv",
                    "table_profile", "mapping_version", "source_row_number",
                    "source_csv_row", "transformation_status", "review_status",
                    "period_label", "calendar",
                }

                def _matched_profiles(item):
                    out = {}
                    rep = item.get("report") or {}
                    tbl_list = rep.get("table_results") or rep.get("tables") or []
                    for tbl in tbl_list:
                        prof = tbl.get("profile_id") or tbl.get("table_profile")
                        if prof and tbl.get("harmonized_csv"):
                            raw_cols = list(tbl.get("output_columns") or tbl.get("columns") or [])
                            data_cols = [
                                c for c in raw_cols
                                if c not in _PROVENANCE_SKIP and not str(c).endswith("__unit")
                            ]
                            num_targets = {
                                cm.get("target")
                                for cm in (tbl.get("column_mappings") or [])
                                if cm.get("transform") == "number" and cm.get("target")
                            }
                            num_originals = {
                                "original::" + str(cm.get("source"))
                                for cm in (tbl.get("column_mappings") or [])
                                if cm.get("transform") == "number" and cm.get("source")
                            }
                            data_cols = [
                                c for c in data_cols
                                if c not in num_originals
                            ]
                            if prof not in out:
                                out[prof] = (data_cols or raw_cols, num_targets)
                    return out

                if is_same_survey:
                    common_profiles = None
                    prof_cols_by_doc = {}
                    for did in picked_ids:
                        pmap = _matched_profiles(doc_map[did])
                        prof_cols_by_doc[did] = pmap
                        common_profiles = set(pmap.keys()) if common_profiles is None else (common_profiles & set(pmap.keys()))
                    common_list = sorted(common_profiles or [])
                    if not common_list:
                        st.warning("No common harmonized table profile was found across all selected documents.")
                    else:
                        chosen_prof = st.selectbox(
                            "Table profile to append (Same-Survey)",
                            options=common_list,
                            key="new_cfg_same_prof",
                        )
                        common_cols = None
                        num_cols = set()
                        for did in picked_ids:
                            cols, nset = prof_cols_by_doc[did].get(chosen_prof, ([], set()))
                            num_cols |= set(nset)
                            common_cols = set(cols) if common_cols is None else (common_cols & set(cols))
                        # Preserve order from first doc; exclude original:: duplicates of numeric columns
                        first_cols = prof_cols_by_doc[picked_ids[0]].get(chosen_prof, ([], set()))[0]
                        col_list = [c for c in first_cols if c in (common_cols or set())]
                        req_cols = col_list[:6]
                        col_types = {c: ("number" if c in num_cols else "text") for c in req_cols}
                        default_fid = f"{picked_datasets[0].lower()}_{chosen_prof}_custom"
                        new_fid = st.text_input("New Fusion ID", value=default_fid, key="new_cfg_fid").strip()
                        new_fname = st.text_input(
                            "Fusion Title",
                            value=f"{picked_datasets[0]} {chosen_prof} ({len(picked_ids)} documents)",
                            key="new_cfg_fname",
                        ).strip()
                        if st.button("Save Fusion Config", type="primary", key="new_cfg_save_btn"):
                            if not new_fid:
                                st.error("Fusion ID cannot be empty.")
                            else:
                                sources = []
                                for idx, did in enumerate(picked_ids):
                                    sources.append({
                                        "id": f"{doc_map[did]['dataset'].lower()}_{idx + 1}_{did[-6:]}",
                                        "dataset": doc_map[did]["dataset"],
                                        "document_id": did,
                                        "table_profile": chosen_prof,
                                        "required_columns": req_cols,
                                        "column_types": col_types,
                                        "column_map": {c: c for c in req_cols},
                                    })
                                cfg_payload = {
                                    "fusion_id": new_fid,
                                    "name": new_fname or new_fid,
                                    "version": "1.0.0",
                                    "description": f"User-created Same-Survey append config for {len(picked_ids)} harmonized documents.",
                                    "operation": "append",
                                    "deduplicate_cpi_months": picked_datasets[0] == "CPI",
                                    "sources": sources,
                                    "output_schema": [
                                        {"name": c, "type": col_types[c]} for c in req_cols
                                    ],
                                }
                                cfg_dir = pathlib.Path(__file__).resolve().parents[2] / "config" / "fusion"
                                cfg_dir.mkdir(parents=True, exist_ok=True)
                                cfg_path = cfg_dir / f"{new_fid}.json"
                                cfg_path.write_text(json.dumps(cfg_payload, indent=2, ensure_ascii=False), encoding="utf-8")
                                st.success(f"Saved config `{new_fid}.json`. Select it in 'Fusion configuration' above to validate & authorize!")
                                st.rerun()
                else:
                    left_did, right_did = picked_ids[0], picked_ids[1]
                    l_profs = _matched_profiles(doc_map[left_did])
                    r_profs = _matched_profiles(doc_map[right_did])
                    if not l_profs or not r_profs:
                        st.warning("Both selected documents need at least one harmonized table profile.")
                    else:
                        c_l, c_r = st.columns(2)
                        l_prof = c_l.selectbox(f"Left table ({doc_map[left_did]['dataset']})", options=sorted(l_profs.keys()), key="new_cfg_l_prof")
                        r_prof = c_r.selectbox(f"Right table ({doc_map[right_did]['dataset']})", options=sorted(r_profs.keys()), key="new_cfg_r_prof")
                        l_key = c_l.selectbox("Left join key", options=l_profs[l_prof][0] or [""], key="new_cfg_l_key")
                        r_key = c_r.selectbox("Right join key", options=r_profs[r_prof][0] or [""], key="new_cfg_r_key")
                        default_fid = f"cross_{doc_map[left_did]['dataset'].lower()}_{doc_map[right_did]['dataset'].lower()}_custom"
                        new_fid = st.text_input("New Fusion ID", value=default_fid, key="new_cfg_cross_fid").strip()
                        new_fname = st.text_input(
                            "Fusion Title",
                            value=f"Cross-Survey: {doc_map[left_did]['dataset']} + {doc_map[right_did]['dataset']}",
                            key="new_cfg_cross_fname",
                        ).strip()
                        if st.button("Save Cross-Survey Config", type="primary", key="new_cfg_cross_save_btn"):
                            if not new_fid or not l_key or not r_key:
                                st.error("Fusion ID and both join keys are required.")
                            else:
                                cfg_payload = {
                                    "fusion_id": new_fid,
                                    "name": new_fname or new_fid,
                                    "version": "1.0.0",
                                    "description": "User-created Cross-Survey join config from harmonized documents.",
                                    "operation": "join",
                                    "join_type": "inner",
                                    "expected_cardinality": "many_to_one",
                                    "join_keys": [{"name": "bridge_key", "left": l_key, "right": r_key, "type": "text"}],
                                    "sources": [
                                        {
                                            "id": f"left_{left_did[-6:]}",
                                            "dataset": doc_map[left_did]["dataset"],
                                            "document_id": left_did,
                                            "table_profile": l_prof,
                                            "required_columns": [l_key],
                                            "column_types": {l_key: "text"},
                                        },
                                        {
                                            "id": f"right_{right_did[-6:]}",
                                            "dataset": doc_map[right_did]["dataset"],
                                            "document_id": right_did,
                                            "table_profile": r_prof,
                                            "required_columns": [r_key],
                                            "column_types": {r_key: "text"},
                                        },
                                    ],
                                    "output_schema": (
                                        [{"name": l_key, "type": "text"}]
                                        if l_key == r_key
                                        else [
                                            {"name": l_key, "type": "text"},
                                            {"name": r_key, "type": "text"},
                                        ]
                                    ),
                                }
                                cfg_dir = pathlib.Path(__file__).resolve().parents[2] / "config" / "fusion"
                                cfg_dir.mkdir(parents=True, exist_ok=True)
                                cfg_path = cfg_dir / f"{new_fid}.json"
                                cfg_path.write_text(json.dumps(cfg_payload, indent=2, ensure_ascii=False), encoding="utf-8")
                                st.success(f"Saved config `{new_fid}.json`. Select it in 'Fusion configuration' above!")
                                st.rerun()

    st.write("")
    left, right = st.columns(2)
    with left:
        with st.expander("Pipeline checklist", expanded=False):
            has_docs = len(documents) > 0
            tagged = has_docs and n_untagged == 0
            if total == 0:
                extraction_check = "No documents"
            elif extracted == total:
                extraction_check = "Done"
            elif extracted:
                extraction_check = "Partial (" + str(extracted) + "/" + str(total) + ")"
            else:
                extraction_check = "Not run"
            # Saved quality and harmonization reports are loaded once for the
            # whole checklist.
            q_state = quality_progress()
            h_state = h_all
            docs_with_quality = q_state["assessed"]
            if not has_docs:
                quality_check = "No documents"
            elif docs_with_quality == 0:
                quality_check = "Not run"
            elif docs_with_quality == len(documents):
                quality_check = "Done"
            else:
                quality_check = (
                    "Partial ("
                    + str(docs_with_quality)
                    + "/"
                    + str(len(documents))
                    + ")"
                )
            if not has_docs:
                harmonization_check = "No documents"
            elif h_state["reported"] == 0:
                harmonization_check = "Not run"
            elif h_state["counts"].get(
                harmonizer.STATUS_NOT_HARMONIZED, 0
            ):
                harmonization_check = (
                    "Review ("
                    + str(h_state["reported"])
                    + "/"
                    + str(len(documents))
                    + " reports)"
                )
            elif h_state["reported"] == len(documents):
                harmonization_check = "Done"
            else:
                harmonization_check = (
                    "Partial ("
                    + str(h_state["reported"])
                    + "/"
                    + str(len(documents))
                    + ")"
                )
            if not h_state["items"]:
                mapping_check = "Not run"
            elif any(
                item["status"] != harmonizer.STATUS_HARMONIZED
                or item.get("unmatched_cells", 0)
                or item.get("review_cells", 0)
                for item in h_state["items"]
            ):
                mapping_check = "Review items"
            else:
                mapping_check = "Done"
            if validation is None:
                validation_check = "Not configured" if not f_state["configs"] else "Not run"
                period_check = "Not run"
            elif validation.get("overall_status") == validator.STATUS_INVALID:
                validation_check = "Failed"
                period_check = "Failed"
            elif validation.get("overall_status") == validator.STATUS_VALID_WITH_WARNINGS:
                validation_check = "Warnings"
                period_check = "Warnings"
            else:
                validation_check = "Passed"
                period_check = "Passed"
            saved_fusion = None
            if selected_config is not None:
                saved_fusion, _ = fusion.load_fusion_report(
                    selected_config.get("fusion_id", "")
                )
            if saved_fusion and saved_fusion.get("status") == fusion.STATUS_FUSED:
                fusion_check = "Saved"
            elif validation is not None and validation.get("overall_status") in (
                validator.STATUS_VALID,
                validator.STATUS_VALID_WITH_WARNINGS,
            ):
                fusion_check = "Ready for authorization"
            elif selected_config is not None:
                fusion_check = "Blocked by validation"
            else:
                fusion_check = "Not authorized"
            selected_datasets = fusion_selected_datasets(selected_config)
            if len(selected_datasets) > 1:
                bridge_info = (selected_config or {}).get("compatibility", {}).get(
                    "cross_dataset_bridge", {}
                )
                bridge_check = (
                    "Declared (review required)"
                    if isinstance(bridge_info, dict) and bridge_info.get("available")
                    else "Rejected: no documented bridge"
                )
            elif selected_datasets:
                bridge_check = "Not required (same dataset)"
            else:
                bridge_check = "Not applicable"
            rows = [
                {"Check": "Source PDFs registered", "Status": "Done" if has_docs else "Incomplete"},
                {"Check": "SHA-256 recorded for each file", "Status": "Done" if has_docs else "Incomplete"},
                {"Check": "Every document has a period tag", "Status": "Done" if tagged else "Incomplete"},
                {"Check": "PDF quality assessed", "Status": quality_check},
                {"Check": "Quality report status", "Status": quality_status_text(q_state)},
                {"Check": "PDF text/tables extracted", "Status": extraction_check},
                {"Check": "Harmonization report", "Status": harmonization_check},
                {"Check": "Mapping reviewed", "Status": mapping_check},
                {"Check": "Fusion validation", "Status": validation_check},
                {"Check": "Fusion authorization/output", "Status": fusion_check},
                {"Check": "CPI-AgSS bridge documented", "Status": bridge_check},
                {"Check": "Regions and periods compatible", "Status": period_check},
            ]
            st.dataframe(pd.DataFrame(rows), hide_index=True)
        st.write("")
        with st.expander("Mapping review (harmonization)", expanded=False):
            if not h_state["items"]:
                mapping_badge = badge("Not run", "pend")
            elif mapping_check == "Review items":
                mapping_badge = badge("Review items", "warn")
            else:
                mapping_badge = badge("Ready", "ok")
            card_title(
                "Mapping review",
                "Saved harmonization reports and their mapping versions.",
                mapping_badge,
            )
            if not h_state["items"]:
                st.markdown(
                    placeholder(
                        "No harmonization reports exist yet. Run harmonization "
                        "on the Harmonization screen."
                    ),
                    unsafe_allow_html=True,
                )
            else:
                mapping_rows = [
                    {
                        "File": item["filename"],
                        "Dataset": item["dataset"],
                        "Status": item["status"],
                        "Tables matched": item["tables_matched"],
                        "Tables skipped": item["tables_skipped"],
                        "Unmatched cells": item["unmatched_cells"],
                        "Review cells": item["review_cells"],
                        "Mapping v.": item["mapping_version"],
                    }
                    for item in h_state["items"]
                ]
                st.dataframe(pd.DataFrame(mapping_rows), hide_index=True)
                if mapping_check == "Review items":
                    st.warning(
                        "Review the Harmonization screen for unmatched values, "
                        "review items and warnings before approval."
                    )
                else:
                    st.success(
                        "Saved mappings processed without unmatched values or "
                        "review items. Validation is still required."
                    )
    with right:
        with st.expander("Unmatched records summary", expanded=False):
            unmatched_total = sum(
                item["unmatched_cells"] for item in h_state["items"]
            )
            review_total = sum(
                item["review_cells"] for item in h_state["items"]
            )
            if not h_state["items"]:
                unmatched_badge = badge("Not run", "pend")
            elif unmatched_total or review_total:
                unmatched_badge = badge("Review items", "warn")
            else:
                unmatched_badge = badge("Clear", "ok")
            card_title(
                "Unmatched records summary",
                "Counts are taken from saved harmonization reports.",
                unmatched_badge,
            )
            if not h_state["items"]:
                st.markdown(
                    empty_state(
                        "🔎",
                        "No harmonization reports",
                        "Run harmonization on the Harmonization screen to see "
                        "unmatched values. Extraction alone cannot answer which "
                        "records match.",
                    ),
                    unsafe_allow_html=True,
                )
            elif not unmatched_total and not review_total:
                st.success(
                    "No unmatched values or review items are recorded in the "
                    "saved harmonization reports."
                )
            else:
                unmatched_rows = [
                    {
                        "File": item["filename"],
                        "Dataset": item["dataset"],
                        "Unmatched cells": item["unmatched_cells"],
                        "Review cells": item["review_cells"],
                        "Status": item["status"],
                    }
                    for item in h_state["items"]
                    if item["unmatched_cells"] or item["review_cells"]
                ]
                st.dataframe(pd.DataFrame(unmatched_rows), hide_index=True)
                st.caption(
                    "Unmatched values remain blank and are never copied as "
                    "equivalent or guessed. Open the Harmonization screen to "
                    "inspect each value and its mapping rule."
                )
            if validation is not None:
                summary = validation.get("summary", {})
                st.caption(
                    "Fusion validation unmatched records: left="
                    + str(summary.get("unmatched_left", 0))
                    + ", right="
                    + str(summary.get("unmatched_right", 0))
                    + ". These are checked again before any output is written."
                )
        st.write("")
        with st.expander("Provenance information", expanded=False):
            card_title("Provenance information")
            if documents:
                frames = [registry_frame(d) for d in active_datasets() if st.session_state.documents[d]]
                frame = pd.concat(frames, ignore_index=True)
                st.dataframe(
                    frame[["File", "Period", "Source", "Source URL", "Retrieved at", "SHA-256 (first 12)"]],
                    hide_index=True,
                )
            else:
                st.caption("No documents registered yet.")
        st.write("")

        fused_for_wf = [
            item
            for item in f_state["fused"]
            if config_matches_workflow({
                "config": (item.get("report") or {}).get("config"),
                "source_hashes": (item.get("report") or {}).get("source_hashes"),
            })
        ]
        if len(fused_for_wf) >= 2:
            with st.expander("Stage 2: Fuse Two Saved Results (Gold Layer)", expanded=False):
                st.caption(
                    "Combine two already-fused datasets into a single Gold dataset "
                    "with full provenance."
                )
                saved_ids = [item["fusion_id"] for item in fused_for_wf]
                col_a, col_b = st.columns(2)
                with col_a:
                    left_id = st.selectbox(
                        "First dataset (Left)",
                        options=saved_ids,
                        index=0,
                        key="stage2_left_id",
                    )
                with col_b:
                    default_b = 1 if len(saved_ids) > 1 else 0
                    right_id = st.selectbox(
                        "Second dataset (Right)",
                        options=saved_ids,
                        index=default_b,
                        key="stage2_right_id",
                    )

                col_op, col_key = st.columns(2)
                with col_op:
                    stage2_op = st.selectbox(
                        "Operation",
                        options=["append", "join"],
                        format_func=lambda op: (
                            "Append (stack rows)"
                            if op == "append"
                            else "Join (match by shared column)"
                        ),
                        key="stage2_op",
                    )
                with col_key:
                    join_key = ""
                    if stage2_op == "join":
                        join_key = st.text_input(
                            "Join key column",
                            value="admin_level_1",
                            key="stage2_join_key",
                            help="Column present in both saved datasets (e.g. admin_level_1, survey, period).",
                        )
                    else:
                        st.text_input(
                            "Join key column",
                            value="(not used for append)",
                            disabled=True,
                            key="stage2_join_key_disabled",
                        )

                default_gold_id = f"gold_{left_id[:16]}_{right_id[:16]}"
                gold_id = st.text_input(
                    "New Gold Fusion ID",
                    value=default_gold_id,
                    key="stage2_gold_id",
                )
                gold_confirm = st.checkbox(
                    "I confirm creating this Stage 2 Gold dataset from the two selected fused results.",
                    key="stage2_confirm",
                )
                if st.button(
                    "Run Stage 2 Fusion",
                    type="primary",
                    disabled=not gold_confirm,
                    key="stage2_run_btn",
                ):
                    with st.spinner("Running Stage 2 fusion..."):
                        res2 = fusion.fuse_saved_datasets(
                            fusion_id=gold_id.strip(),
                            left_fusion_id=left_id,
                            right_fusion_id=right_id,
                            operation=stage2_op,
                            join_key=join_key.strip() if stage2_op == "join" else None,
                        )
                    if res2.get("status") == fusion.STATUS_FUSED:
                        st.success(
                            f"Stage 2 Gold dataset `{gold_id.strip()}` created "
                            f"({res2.get('summary', {}).get('output_rows', 0)} rows). "
                            "Open the Results page to inspect and analyze it."
                        )
                    else:
                        for err in res2.get("errors", []):
                            st.error(err)


# =====================================================================
