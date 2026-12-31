"""Daily run: pull clips from Drive for the chosen date(s), process them, rebuild reports and the upload-coverage sheet.
Usage:  python daily.py                      -> yesterday
        python daily.py 05-11-2026           -> one date
        python daily.py 01-11-2026 05-11-2026 -> a date range (inclusive)
        python daily.py today"""
import sys, datetime, subprocess, pathlib
from common import *

def parse_day(s):
    s = s.strip().lower()
    if s == "today": return datetime.date.today()
    if s == "yesterday": return datetime.date.today() - datetime.timedelta(days=1)
    for fmt in ("%d-%m-%Y", "%d.%m.%Y", "%d/%m/%Y", "%Y-%m-%d", "%d-%m-%y", "%d.%m.%y"):
        try: return datetime.datetime.strptime(s, fmt).date()
        except ValueError: pass
    raise SystemExit(f"Could not read date '{s}'. Use DD-MM-YYYY, e.g. 05-11-2026")

def main(argv):
    args = [a for a in argv if a.strip()]
    if not args: d1 = d2 = parse_day("yesterday")
    elif len(args) == 1: d1 = d2 = parse_day(args[0])
    else: d1, d2 = sorted((parse_day(args[0]), parse_day(args[1])))
    dates = {d1 + datetime.timedelta(days=i) for i in range((d2 - d1).days + 1)}
    print(f"== Dates: {d1:%d-%m-%Y}" + (f" to {d2:%d-%m-%Y}" if d2 != d1 else "") + f" ({len(dates)} day(s))")

    print("== 1. Drive sync")
    import drive_sync
    new = drive_sync.sync(download=True, since=None, dates=dates)
    print(f"   {len(new)} new file(s) downloaded")

    print("== 2. Processing")
    from pipeline import process
    from identify import folder_day_from
    seen = load_json(drive_sync.SEEN, {}); idx = load_json(INDEX, {})
    done_srcs = {v["src"] for v in idx.values() if v.get("status") == "done"}
    todo = [(k, v) for k, v in seen.items() if v.get("path") and pathlib.Path(v["path"]).exists() and v["path"] not in done_srcs
            and drive_sync.date_of(v.get("rel", ""), v["name"]) in dates]
    print(f"   {len(todo)} file(s) to process")
    for i, (drive_id, v) in enumerate(todo, 1):
        fid, st = process(pathlib.Path(v["path"]), folder_day_from(tuple(v.get("rel", "").strip("/").split("/"))), drive_id=drive_id, name=v["name"])
        print(f"   [{i}/{len(todo)}] {st:8s} {v['name']}", flush=True)
        if st.startswith("error") and "daily free quota" in st:
            print("   Gemini daily free quota used up - run again tomorrow for the rest."); break

    print("== 3. Reports")
    import report; report.build(); report.build(confirmed_only=True)
    print("== 4. Upload coverage (from the Drive listing)")
    for y, m in sorted({(d.year, d.month) for d in dates}):
        out = HERE / "reports" / f"upload_coverage_{y}-{m:02d}.xlsx"
        last = max(d.day for d in dates if (d.year, d.month) == (y, m))
        subprocess.run([sys.executable, str(HERE / "coverage.py"), str(DATA / "drive_listing.json"), str(out), str(y), str(m), str(last)])
    print("Done. Open the review screen with review.bat")

if __name__ == "__main__":
    main(sys.argv[1:])
