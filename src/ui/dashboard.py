from ui.common import *

# SCREEN: DASHBOARD
# =====================================================================
def page_dashboard():
    docs = st.session_state.documents
    documents = all_docs()
    total = sum(d["size"] for d in documents)
    percent = round(100 * total / (MAX_TOTAL_MB * 1024 * 1024), 1)
    ess_label, ess_kind, ess_note = ess_status()

    page_header(
        "Executive Overview",
        "Document registry, ESS connection and pipeline status at a glance.",
    )

    columns = st.columns(len(SURVEYS) + 2)
    for index, (dataset, cfg) in enumerate(SURVEYS.items()):
        accent = "green" if index % 2 else "navy"
        columns[index].markdown(
            kpi_card(
                dataset + " reports",
                str(len(docs[dataset])),
                "limit " + str(cfg["max_files"]),
                accent,
            ),
            unsafe_allow_html=True,
        )
    columns[len(SURVEYS)].markdown(
        kpi_card(
            "Total storage",
            fmt_size(total),
            str(percent) + "% of limit · PDFs saved to disk",
        ),
        unsafe_allow_html=True,
    )
    columns[len(SURVEYS) + 1].markdown(
        kpi_card("ESS connection", ess_label, ess_note, "green", True),
        unsafe_allow_html=True,
    )

    stages = pipeline_stages()
    ready = len([s for s in stages if s[1] == "ok"])
    st.write("")
    with card("pipeline"):
        card_title(
            "Pipeline progress",
            "Six-stage workflow. Only genuinely completed stages count.",
            badge(str(ready) + " of 6 ready", "ok" if ready else "pend"),
        )
        st.markdown(stepper_html(stages), unsafe_allow_html=True)
        st.progress(ready / 6)
        st.caption(
            "Acquisition, PDF extraction, quality assessment, harmonization, "
            "validation and configuration-driven fusion are available. Fusion "
            "remains locked by default because no real compatible fusion "
            "configuration is currently supplied."
        )
        q_state = quality_progress()
        if q_state["total"]:
            st.caption(
                "Quality assessment: "
                + str(q_state["assessed"])
                + "/"
                + str(q_state["total"])
                + " document(s) assessed · "
                + quality_status_text(q_state)
            )
        else:
            st.caption(
                "Quality assessment becomes available after a PDF is registered "
                "and extracted."
            )
        h_state = harmonization_progress()
        if h_state["total"]:
            st.caption(
                "Harmonization: "
                + str(h_state["reported"])
                + "/"
                + str(h_state["total"])
                + " document(s) have a report · "
                + harmonization_status_text(h_state)
            )
        else:
            st.caption(
                "Harmonization becomes available after extraction and quality "
                "assessment. CPI and AgSS are processed separately."
            )
        f_state = fusion_progress()
        if f_state["fused"]:
            st.caption(
                "Fusion: "
                + str(len(f_state["fused"]))
                + " saved dataset(s) under data/fused/ · validation reports "
                "and source lineage are available on Results."
            )
        elif f_state["configs"]:
            st.caption(
                "Fusion: "
                + str(len(f_state["valid_configs"]))
                + "/"
                + str(len(f_state["configs"]))
                + " configuration(s) passed static validation. Data checks and "
                "human authorization are required before output."
            )
        else:
            st.caption(
                "Fusion: no configuration is present. The validator and engine "
                "are implemented, but no real CPI-AgSS bridge or safe real "
                "configuration is available, so authorization stays locked."
            )

    st.write("")
    left, right = st.columns([3, 2])
    with left:
        with card("composition"):
            card_title("Registry composition", "Documents by dataset and source.")
            rows = []
            for dataset in SURVEYS:
                items = docs[dataset]
                manual = len([d for d in items if d["method"] == "Manual upload"])
                tagged = len([d for d in items if d["year"] is not None])
                rows.append(
                    {
                        "Dataset": dataset,
                        "Documents": len(items),
                        "Period-tagged": tagged,
                        "Storage": fmt_size(sum(d["size"] for d in items)),
                        "Manual upload": manual,
                        "ESS retrieval": len(items) - manual,
                    }
                )
            st.dataframe(pd.DataFrame(rows), hide_index=True)
            st.button(
                "Manage documents →",
                key="dash_go_docs",
                type="primary",
                on_click=go_to,
                args=(NAV_ITEMS[1],),
            )
    with right:
        with card("activity"):
            card_title("Recent activity")
            log_entries = list(st.session_state.activity_log or [])
            st.markdown(
                activity_html(log_entries[-8:]),
                unsafe_allow_html=True,
            )
            if log_entries:
                log_csv = pd.DataFrame(log_entries).to_csv(index=False).encode("utf-8-sig")
                st.download_button(
                    "Download Activity Log (CSV)",
                    data=log_csv,
                    file_name="ess_activity_log.csv",
                    mime="text/csv",
                    key="dash_dl_activity_log",
                )


# =====================================================================
