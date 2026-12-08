import os
import sys

import streamlit as st

_SRC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

st.set_page_config(
    page_title="ESS Data Fusion",
    page_icon="🇪🇹",
    layout="wide",
    initial_sidebar_state="expanded",
)

from ui.common import APP_STAGE, CSS, NAV_ITEMS, init_state, render_header, render_sidebar_stepper, show_flash  # noqa: E402
from ui.approval import page_approval  # noqa: E402
from ui.dashboard import page_dashboard  # noqa: E402
from ui.documents import page_documents  # noqa: E402
from ui.extraction import page_extraction  # noqa: E402
from ui.harmonization import page_harmonization  # noqa: E402
from ui.results import page_results  # noqa: E402

init_state()
st.markdown(CSS, unsafe_allow_html=True)
render_header()

with st.container(key="nav"):
    page = st.radio(
        "Navigation",
        NAV_ITEMS,
        horizontal=True,
        label_visibility="collapsed",
        key="nav_page",
    )

render_sidebar_stepper(page)
show_flash()

PAGE_FUNCTIONS = {
    NAV_ITEMS[0]: page_dashboard,
    NAV_ITEMS[1]: page_documents,
    NAV_ITEMS[2]: page_extraction,
    NAV_ITEMS[3]: page_harmonization,
    NAV_ITEMS[4]: page_approval,
    NAV_ITEMS[5]: page_results,
}
PAGE_FUNCTIONS[page]()

st.caption("ESS Data Fusion Prototype | " + APP_STAGE + " | Not official ESS statistics")
