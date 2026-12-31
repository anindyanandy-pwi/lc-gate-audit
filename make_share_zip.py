"""Create a zip of the tool to install on another PC. Excludes processed data, secrets and the sign-in token."""
import zipfile, pathlib, datetime
HERE = pathlib.Path(__file__).resolve().parent
SKIP_DIRS = {"data", ".venv", "__pycache__", "bench", "reports"}
SKIP_FILES = {"token.json", "keys.env", "_oauth_pending.json"}
out = HERE.parent / f"lc_audit_{datetime.date.today():%Y%m%d}.zip"
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for f in HERE.rglob("*"):
        rel = f.relative_to(HERE)
        if f.is_dir() or rel.parts[0] in SKIP_DIRS or f.name in SKIP_FILES or f.suffix == ".pyc": continue
        z.write(f, pathlib.Path("lc_audit") / rel)
print("written", out)
