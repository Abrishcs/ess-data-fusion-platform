"""Quick check: can app.py be imported without Streamlit actually running."""
import ast
import pathlib

src = pathlib.Path("app.py").read_text(encoding="utf-8")
ast.parse(src)
print("AST parse: OK")

# Check pdf_store imports cleanly
import sys, os
sys.path.insert(0, str(pathlib.Path("src").resolve()))
import pdf_store
print("pdf_store import: OK")
print("storage_root:", pdf_store.storage_root())
print("disk_path example:", pdf_store.disk_path("AgSS", "a" * 64))
print("All checks passed.")

