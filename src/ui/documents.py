from ui.common import *

# SCREEN: DOCUMENTS
# =====================================================================
def render_period_tag_inputs(dataset, key_prefix):
    """Year + period inputs. Returns (year, sub, valid, message)."""
    cal = SURVEYS[dataset]["calendar"]
    c1, c2 = st.columns(2)
    year = c1.number_input(
        "Year",
        min_value=1900,
        max_value=2200,
        value=None,
        step=1,
        placeholder="e.g. a reporting year",
        key=key_prefix + "_year",
    )
    sub_in = None
    if cal["type"] == "annual":
        c2.caption("Annual dataset: only the year is needed.")
    elif cal["type"] == "irregular":
        sub_in = c2.text_input("Period label", key=key_prefix + "_sub")
    else:
        sub_in = c2.selectbox(
            "Period",
            period_options(cal),
            index=None,
            placeholder="Choose a period",
            key=key_prefix + "_sub",
        )
    if year is None:
        return None, None, False, "Enter the year."
    sub, error = normalize_sub(dataset, sub_in)
    if error:
        return None, None, False, "Choose the period."
    return int(year), sub, True, ""


def render_uploader(dataset, ver):
    cfg = SURVEYS[dataset]
    docs = st.session_state.documents[dataset]
    with card("up_" + dataset):
        card_title(
            dataset + " reports",
            cfg["full_name"] + " · " + calendar_text(cfg["calendar"]),
        )
        files = st.file_uploader(
            "Drag and drop " + dataset + " PDF(s) here",
            type="pdf",
            accept_multiple_files=True,
            key=dataset.lower() + "_up_" + ver,
        )
        file_list = list(files) if files else []
        if file_list:
            st.dataframe(staged_frame(dataset, file_list), hide_index=True)
            st.caption(
                str(len(file_list))
                + " file(s) selected but NOT saved yet. Stored files are "
                "never replaced unless you tick the box below."
            )

        tag = st.checkbox(
            "Tag these files with a reporting period (recommended)",
            key=dataset.lower() + "_tag_" + ver,
        )
        year = None
        sub = None
        per_file_tags = None
        tag_ok = True
        if tag:
            if len(file_list) > 1:
                per_file_tags = []
                bad_messages = []
                for idx, uf in enumerate(file_list):
                    st.caption("Period for: **" + str(uf.name) + "**")
                    fy, fs, f_ok, f_msg = render_period_tag_inputs(
                        dataset, dataset.lower() + "_tagin_" + ver + "_" + str(idx)
                    )
                    per_file_tags.append((fy, fs))
                    if not f_ok:
                        tag_ok = False
                        bad_messages.append(str(uf.name) + ": " + f_msg)
                if not tag_ok:
                    st.caption(" | ".join(bad_messages) + " Or untick the tag box.")
            else:
                year, sub, tag_ok, message = render_period_tag_inputs(
                    dataset, dataset.lower() + "_tagin_" + ver
                )
                if not tag_ok:
                    st.caption(message + " Or untick the tag box.")
        else:
            st.caption(
                "Untagged files cannot be used for fusion later. You can "
                "tag them afterwards in the registry section."
            )

        replace = False
        if docs:
            replace = st.checkbox(
                "Allow replacing stored " + dataset + " files with the same name",
                key=dataset.lower() + "_rep_" + ver,
            )
        st.button(
            "Add selected " + dataset + " files",
            key=dataset.lower() + "_add_" + ver,
            type="primary",
            disabled=(not file_list) or (not tag_ok),
            on_click=process_uploads,
            args=(dataset, file_list, replace, year, sub, per_file_tags),
        )


def render_option_a(ver):
    st.caption(
        "Limits: PDF only, up to "
        + str(MAX_FILE_MB)
        + " MB per file. Nothing is saved until you click an Add button."
    )
    names = active_datasets()
    columns = st.columns(len(names))
    for column, dataset in zip(columns, names):
        with column:
            render_uploader(dataset, ver)


def render_option_b(ver):
    cat = st.session_state.catalogue
    status = cat["status"]
    label, kind_badge, note = ess_status()
    with card("optb"):
        card_title(
            "ESS public report retrieval",
            "Search the approved catalogue of public ESS reports.",
            badge(label, kind_badge),
        )
        if status == "PENDING":
            st.warning(
                "CONNECTION PENDING: the ESS website and its report catalogue "
                "have not been verified. You can set the controls, but no "
                "reports are listed, no availability is claimed, and nothing "
                "is downloaded."
            )
        elif status == "NOT_CHECKED":
            st.info("Catalogue configured. Click 'Check ESS report catalogue'.")
        elif status == "CONNECTED":
            st.success("ESS catalogue connected. " + cat["message"])
        else:
            st.error(status + ": " + cat["message"])

        c1, c2, c3 = st.columns([1, 1, 1.4])
        cur_year = datetime.now().year
        from_year = int(
            c1.number_input(
                "From year",
                min_value=1900,
                max_value=2200,
                value=cur_year - 4,
                step=1,
                key="b_from_year",
            )
        )
        to_year = int(
            c2.number_input(
                "To year",
                min_value=1900,
                max_value=2200,
                value=cur_year,
                step=1,
                key="b_to_year",
            )
        )
        wf_active = active_datasets()
        wf_key = "_".join(wf_active)
        datasets = c3.multiselect(
            "Datasets",
            list(SURVEYS),
            default=wf_active,
            key="b_datasets_" + wf_key,
        )
        if from_year > to_year:
            st.warning("'From year' is after 'To year'; swapping range automatically.")
            from_year, to_year = to_year, from_year
        years = max(1, to_year - from_year + 1)
        latest = to_year
        st.caption(
            "Use the same calendar (Gregorian or Ethiopian) that the ESS "
            "catalogue uses for its reporting years."
        )

        if not datasets:
            st.info("Select at least one dataset.")
            return

        month_labels = {
            "01": "01 - Jan",
            "02": "02 - Feb",
            "03": "03 - Mar",
            "04": "04 - Apr",
            "05": "05 - May",
            "06": "06 - Jun",
            "07": "07 - Jul",
            "08": "08 - Aug",
            "09": "09 - Sep",
            "10": "10 - Oct",
            "11": "11 - Nov",
            "12": "12 - Dec",
        }
        month_codes = list(month_labels.keys())

        p_col1, p_col2, p_col3 = st.columns([1, 1, 1.4])
        from_m = "01"
        to_m = "12"
        agss_season = "All"
        if "CPI" in datasets:
            from_m = p_col1.selectbox(
                "CPI from month",
                options=month_codes,
                index=0,
                format_func=lambda m: month_labels[m],
                key="b_from_month",
            )
            to_m = p_col2.selectbox(
                "CPI to month",
                options=month_codes,
                index=11,
                format_func=lambda m: month_labels[m],
                key="b_to_month",
            )
        else:
            p_col1.caption("CPI from month (select CPI)")
            p_col2.caption("CPI to month (select CPI)")

        if "AgSS" in datasets:
            agss_season = p_col3.selectbox(
                "AgSS season",
                options=["All", "Meher", "Belg"],
                index=0,
                key="b_agss_season",
            )
        else:
            p_col3.caption("AgSS season (select AgSS)")

        raw_expected, notes = expected_periods(datasets, latest, years)
        expected = []
        for ds, yr, sub in raw_expected:
            if ds == "CPI" and sub in month_labels:
                if from_m <= to_m:
                    if not (from_m <= sub <= to_m):
                        continue
                else:
                    if not (sub >= from_m or sub <= to_m):
                        continue
            if ds == "AgSS" and agss_season != "All" and sub != agss_season:
                continue
            expected.append((ds, yr, sub))
        plan = []
        for dataset in datasets:
            count = len([p for p in expected if p[0] == dataset])
            plan.append(dataset + ": " + str(count))
        st.caption(
            "Retrieval PLAN (not availability): years "
            + str(latest - years + 1)
            + " to "
            + str(latest)
            + " | expected reports - "
            + ", ".join(plan)
        )
        for line in notes:
            st.caption(line)

        st.button(
            "Check ESS report catalogue",
            key="b_check",
            disabled=not connection_configured(),
            on_click=check_catalogue,
        )
        if not connection_configured():
            st.caption(
                "Disabled: set ESS_CATALOGUE_URL and ALLOWED_HOSTS at the top "
                "of app.py only after the ESS site and catalogue are verified."
            )

        if status != "CONNECTED":
            st.info(
                "Available and missing periods and the report list cannot be "
                "shown until the catalogue is connected. No reports are "
                "assumed to exist."
            )
            st.button(
                "Retrieve selected reports",
                key="b_retrieve_off",
                type="primary",
                disabled=True,
                help="Unavailable: ESS connection pending.",
            )
            return

        entries = cat["entries"]
        available = set((e["dataset"], e["year"], e["sub"]) for e in entries)
        missing = [p for p in expected if p not in available]
        n_available = len(expected) - len(missing)

        m1, m2, m3 = st.columns(3)
        m1.markdown(kpi_card("Expected", str(len(expected))), unsafe_allow_html=True)
        m2.markdown(
            kpi_card("Available", str(n_available), accent="green"),
            unsafe_allow_html=True,
        )
        m3.markdown(kpi_card("Missing", str(len(missing))), unsafe_allow_html=True)
        if missing:
            with st.expander("Missing reporting periods"):
                st.write(", ".join(period_label(d, y, s) for d, y, s in missing))

        expected_set = set(expected)
        visible = [
            e for e in entries if (e["dataset"], e["year"], e["sub"]) in expected_set
        ]
        visible.sort(key=lambda e: (e["dataset"], -e["year"], e["sub"] or ""))
        if not visible:
            st.info("No catalogue entries match the selected period and datasets.")
            return

        stored_urls = set(doc["source_url"] for doc in all_docs() if doc["source_url"])

        k_col1, k_col2, k_col3 = st.columns([2.5, 1, 1])
        keyword = k_col1.text_input(
            "Filter by title keyword",
            value="",
            placeholder="e.g. Area and Production, Livestock, October",
            key="b_filter_keyword",
        ).strip().lower()
        hide_stored = k_col2.checkbox(
            "Hide stored",
            value=False,
            key="b_hide_stored",
        )
        select_all_shown = k_col3.checkbox(
            "Select all shown",
            value=False,
            key="b_select_all_shown",
        )

        filtered = []
        for e in visible:
            if keyword and keyword not in e["title"].lower() and keyword not in e["url"].lower():
                continue
            if hide_stored and e["url"] in stored_urls:
                continue
            filtered.append(e)

        st.caption(f"Showing {len(filtered)} of {len(visible)} matching report(s).")
        if not filtered:
            st.info("No reports match the current filters. Clear a filter above.")
            return

        rows = []
        for e in filtered:
            is_stored = e["url"] in stored_urls
            p_disp = month_labels.get(e["sub"], e["sub"] or "-")
            rows.append(
                {
                    "Select": bool(select_all_shown and not is_stored),
                    "Dataset": e["dataset"],
                    "Year": e["year"],
                    "Period": p_disp,
                    "Title": e["title"],
                    "Stored": "Yes" if is_stored else "No",
                    "URL": e["url"],
                }
            )
        st.markdown("**Review the list, then tick the reports to retrieve:**")
        edited = st.data_editor(
            pd.DataFrame(rows),
            hide_index=True,
            disabled=["Dataset", "Year", "Period", "Title", "Stored", "URL"],
            key="b_editor_" + ver,
        )
        flags = edited["Select"].tolist()
        selected = []
        for index, entry in enumerate(filtered):
            if flags[index] and entry["url"] not in stored_urls:
                selected.append(entry)
        st.caption(
            str(len(selected))
            + " report(s) selected (already-stored ones are skipped)."
        )
        if st.button(
            "Retrieve selected reports",
            key="b_retrieve",
            type="primary",
            disabled=not selected,
        ):
            retrieve_reports(selected)
            st.rerun()


def render_option_cards():
    method = st.session_state.acq_method
    label, kind_badge, note = ess_status()
    col_a, col_b = st.columns(2)
    with col_a:
        with card("opt_a"):
            card_title(
                "Option A · Manual upload",
                "Drag and drop PDFs from your computer.",
                badge("Available", "ok"),
            )
            st.button(
                "✓ Active" if method == "A" else "Use manual upload",
                key="pick_a",
                type="primary" if method == "A" else "secondary",
                on_click=set_method,
                args=("A",),
            )
    with col_b:
        with card("opt_b"):
            card_title(
                "Option B · ESS public report retrieval",
                "Select a 1 to 5 year period and fetch published reports.",
                badge(label, kind_badge),
            )
            st.button(
                "✓ Active" if method == "B" else "Use ESS retrieval",
                key="pick_b",
                type="primary" if method == "B" else "secondary",
                on_click=set_method,
                args=("B",),
            )


def render_registry():
    rver = str(st.session_state.reg_version)
    docs = st.session_state.documents
    st.markdown(
        '<div class="card-title" style="font-size:1.2rem;margin:8px 0 4px 0;">'
        "Document Registry</div>"
        '<div class="card-sub">Both acquisition methods feed this one registry. '
        "Total size limit: " + str(MAX_TOTAL_MB) + " MB.</div>",
        unsafe_allow_html=True,
    )
    for dataset in active_datasets():
        cfg = SURVEYS[dataset]
        count_text = str(len(docs[dataset])) + " of " + str(cfg["max_files"])
        with card("reg_" + dataset):
            card_title(dataset + " reports", cfg["full_name"], badge(count_text, "info"))
            if not docs[dataset]:
                st.markdown(
                    empty_state("📄", "No documents stored", "Nothing in this section yet."),
                    unsafe_allow_html=True,
                )
                continue
            ordered = sorted(docs[dataset], key=sort_key)
            table_df = registry_frame(dataset).drop(columns=["Period"]).copy()
            table_df.insert(0, "Select", False)
            table_df.insert(2, "Year", [d.get("year") for d in ordered])
            table_df.insert(3, "Period", [d.get("sub") or None for d in ordered])
            p_opts = period_options(cfg["calendar"])
            edited_df = st.data_editor(
                table_df,
                hide_index=True,
                disabled=[col for col in table_df.columns if col not in ("Select", "Year", "Period")],
                column_config={
                    "Select": st.column_config.CheckboxColumn(
                        "Select",
                        help="Tick documents to remove.",
                        default=False,
                    ),
                    "Year": st.column_config.NumberColumn(
                        "Year",
                        help="Double-click to edit reporting year.",
                        min_value=1900,
                        max_value=2200,
                        step=1,
                        format="%d",
                    ),
                    "Period": st.column_config.SelectboxColumn(
                        "Period",
                        help="Select reporting period.",
                        options=p_opts,
                    ),
                },
                key="reg_tbl_" + dataset + "_" + rver,
            )
            period_changes = []
            for idx, doc in enumerate(ordered):
                if idx >= len(edited_df):
                    break
                raw_y = edited_df.iloc[idx]["Year"]
                new_y = None if pd.isna(raw_y) else int(raw_y)
                raw_p = edited_df.iloc[idx]["Period"]
                new_p = None if (raw_p is None or (isinstance(raw_p, float) and pd.isna(raw_p)) or str(raw_p).strip() == "") else str(raw_p).strip()
                if new_y != doc.get("year") or new_p != (doc.get("sub") or None):
                    period_changes.append((doc["id"], new_y, new_p))
            if period_changes:
                st.button(
                    "Save period changes (" + str(len(period_changes)) + ")",
                    key="save_pe_" + dataset + "_" + rver,
                    type="primary",
                    on_click=apply_period_edits_batch,
                    args=(period_changes,),
                )
            chosen_ids = [
                ordered[idx]["id"]
                for idx, ticked in enumerate(edited_df["Select"].tolist())
                if bool(ticked) and idx < len(ordered)
            ]
            if chosen_ids:
                c_conf, c_btn = st.columns([2, 1])
                confirm_rm = c_conf.checkbox(
                    "Confirm removing " + str(len(chosen_ids)) + " selected document(s)",
                    key="rm_conf_" + dataset + "_" + rver,
                )
                c_btn.button(
                    "Remove selected (" + str(len(chosen_ids)) + ")",
                    key="rm_btn_" + dataset + "_" + rver,
                    type="primary",
                    disabled=not confirm_rm,
                    on_click=remove_multiple,
                    args=(dataset, chosen_ids),
                )
            with st.expander("Show full SHA-256 values"):
                full = [{"File": d["name"], "SHA-256": d["checksum"]} for d in ordered]
                st.dataframe(pd.DataFrame(full), hide_index=True)




def render_manifest_card(key):
    with card("manifest_" + key):
        card_title(
            "Registry manifest",
            "A CSV of every stored document and rule file with its SHA-256.",
            badge("Download to keep", "warn"),
        )
        st.warning(PERSISTENCE_NOTE)
        frame = manifest_frame()
        st.download_button(
            "Download manifest (CSV)",
            data=frame.to_csv(index=False),
            file_name="ess_registry_manifest.csv",
            mime="text/csv",
            key="dl_manifest_" + key,
            disabled=frame.empty,
        )
        if frame.empty:
            st.caption("Nothing to export yet.")


def page_documents():
    ver = str(st.session_state.ui_version)
    page_header(
        "Document Acquisition",
        "Choose how to bring official ESS reports into the registry.",
    )
    st.info(
        "Use official, published ESS digital PDFs only. "
        "Do not upload confidential microdata or unpublished drafts."
    )
    if st.session_state.get("registry_error"):
        st.error(
            "Persistent registry unavailable: "
            + st.session_state.registry_error
            + " The app is using the session cache; fix the database before "
            + "relying on restart persistence."
        )
    render_workflow_selector()
    render_option_cards()
    if st.session_state.acq_method == "A":
        render_option_a(ver)
    else:
        render_option_b(ver)
    render_registry()
    with st.expander("Danger zone: clear all documents", expanded=False):
        has_docs = len(all_docs()) > 0
        st.write(
            "Removes every stored report from the registry and deletes its "
            "saved PDF from disk."
        )
        confirm = st.checkbox(
            "I understand this cannot be undone.", key="clear_conf_" + ver
        )
        st.button(
            "Clear all documents",
            key="clear_btn_" + ver,
            disabled=not (confirm and has_docs),
            on_click=clear_all,
        )


# =====================================================================
