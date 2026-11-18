"""Smoke-test all six screens with an isolated SQLite registry.

Run from the project root:
    python src/test_screens.py

The real data/ess_registry.db is never opened or modified.
"""
import os
import pathlib
import shutil
import sys
import tempfile

_SRC_DIR = pathlib.Path(__file__).parent.resolve()
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

_TEMP_ROOT = pathlib.Path(tempfile.mkdtemp(prefix="ess_screen_db_"))
_DB_PATH = _TEMP_ROOT / "ess_registry.db"
os.environ["ESS_REGISTRY_DB"] = str(_DB_PATH)

import registry  # noqa: E402

registry._DB_PATH = _DB_PATH

from streamlit.testing.v1 import AppTest  # noqa: E402

_PROJECT_ROOT = _SRC_DIR.parent
at = AppTest.from_file(str(_PROJECT_ROOT / "app.py"), default_timeout=30).run()
print("Initial run exceptions:", len(at.exception))
print("Isolated registry DB:", registry.db_path())
print("Registry DB created:", _DB_PATH.is_file())

nav_items = [
    "📊 Dashboard",
    "📁 Documents",
    "🔍 Extraction",
    "🔀 Harmonization",
    "✅ Approval",
    "📤 Results",
]
all_ok = True
for item in nav_items:
    at.radio(key="nav_page").set_value(item).run()
    exc_count = len(at.exception)
    print(f"Screen [{item}]: exceptions={exc_count}")
    if exc_count > 0:
        all_ok = False
        for e in at.exception:
            print("  Exception:", e)

if all_ok:
    print("\nALL 6 SCREENS RENDERED SUCCESSFULLY WITH 0 EXCEPTIONS.")
else:
    print("\nSOME SCREENS HAD EXCEPTIONS.")

shutil.rmtree(_TEMP_ROOT, ignore_errors=True)
if not all_ok:
    sys.exit(1)
