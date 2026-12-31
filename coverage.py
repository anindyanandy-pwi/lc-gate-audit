"""Upload-coverage report: for every active NI LC gate and day, was a clip uploaded ON TIME, LATE, or NOT AT ALL?
Upload time = Google Drive's own 'createdTime' (cannot be altered by the uploader). Cutoff rule from config/settings.yaml (upload_cutoff).
Usage: python coverage.py data/drive_listing.json reports/upload_coverage_2026-11.xlsx 2026 11 [last-day]
Also writes a frozen copy in reports/snapshots/ stamped with the time it was made."""
import sys, pathlib, datetime, calendar, json, shutil
from collections import defaultdict
from identify import identify, folder_day_from, GATES
from common import SETTINGS, HERE
import openpyxl
from openpyxl.styles import PatternFill, Font, Alignment
from openpyxl.utils import get_column_letter

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
CUT = SETTINGS.get("upload_cutoff", {}) or {}     # either upload_cutoff: {days_after, time} or flat upload_cutoff_days_after / upload_cutoff_time
CUT_DAYS = int(SETTINGS.get("upload_cutoff_days_after", CUT.get("days_after", 1))); CUT_HM = str(SETTINGS.get("upload_cutoff_time", CUT.get("time", "10:00")))
def cutoff_for(day):
    h, m = map(int, CUT_HM.split(":")); return datetime.datetime.combine(day + datetime.timedelta(days=CUT_DAYS), datetime.time(h, m), IST)
RULE_TEXT = f"Clips recorded on day D must be uploaded to Google Drive on or before {CUT_HM} hrs on D+{CUT_DAYS} (an upload at {CUT_HM}:59 is on time). Upload time is Google Drive's own record of when the file was uploaded."

def main(src, out, year, month, upto=None):
    now = datetime.datetime.now(IST)
    upto = min(upto or 31, calendar.monthrange(year, month)[1]); days = [datetime.date(year, month, d) for d in range(1, upto + 1)]
    src = pathlib.Path(src)
    items = json.loads(src.read_text(encoding="utf-8")) if src.suffix == ".json" else \
            [{"rel": str(f.parent.relative_to(src)).replace("\\", "/") + "/", "name": f.name, "createdTime": None} for f in src.rglob("*") if f.is_file()]
    first = {}; station_only = defaultdict(list); unresolved = []
    for x in items:
        r = identify(x["rel"] + x["name"], folder_day_from(tuple(p for p in x["rel"].strip("/").split("/") if p)), name=x["name"])
        if not r["date"] or (r["date"].year, r["date"].month) != (year, month): 
            if not r["date"]: unresolved.append(x["rel"] + x["name"])
            continue
        up = datetime.datetime.fromisoformat(x["createdTime"].replace("Z", "+00:00")).astimezone(IST) if x.get("createdTime") else None
        if r["station"] and not r["gates"]: station_only[(r["station"], r["date"])].append(up); continue
        if r["ambiguous"]: unresolved.append(x["rel"] + x["name"]); continue
        for g in r["gates"]:
            k = (r["station"], g, r["date"]); first[k] = min(first[k], up) if (k in first and up and first[k]) else (first.get(k) or up)
    gates = sorted([g for g in GATES if (g.get("active") or "yes").lower() != "no"], key=lambda g: (g["aen"] or "", g["station"] or "", g["lc_no"]))

    def status(g, day):
        k = (g["station"], g["lc_no"], day); cut = cutoff_for(day)
        if k in first:
            up = first[k]
            if up is None: return "OK", "upload time unknown"
            return ("OK", f"uploaded {up:%d-%m %H:%M}") if up.replace(second=0, microsecond=0) <= cut else ("LATE", f"uploaded {up:%d-%m %H:%M}")
        if (g["station"], day) in station_only:
            ups = [u for u in station_only[(g["station"], day)] if u]; up = min(ups) if ups else None
            st = "S" if (up is None or up.replace(second=0, microsecond=0) <= cut) else "S-LATE"
            return st, "station uploaded, gate not identifiable from file name" + (f" ({up:%d-%m %H:%M})" if up else "")
        return ("AWAITED", "cutoff not yet reached") if now < cut else ("MISSING", "no clip uploaded")

    wb = openpyxl.Workbook()
    F = {"OK": "C6EFCE", "LATE": "FFC000", "MISSING": "F8696B", "AWAITED": "D9D9D9", "S": "FFEB9C", "S-LATE": "FFC000"}
    bold = Font(bold=True); wrap = Alignment(wrap_text=True, vertical="top")
    # ---- sheet 1: daily summary
    ws = wb.active; ws.title = "Daily summary"
    ws.append([f"NI LC gates - voice-logger upload position, {calendar.month_name[month]} {year}"]); ws["A1"].font = Font(bold=True, size=14)
    ws.append([f"Position as on {now:%d-%m-%Y %H:%M} hrs (IST)."]); ws.append([f"Cutoff rule: {RULE_TEXT}"]); ws.append([])
    ws.append(["Date", "Cutoff", "Active gates", "Uploaded on time", "Uploaded late", "Station uploaded, gate unclear", "NOT uploaded", "Gates NOT uploaded", "Gates uploaded LATE (upload time)"])
    for c in ws[5]: c.font = bold; c.alignment = wrap
    for day in days:
        sts = [(g, *status(g, day)) for g in gates]
        cnt = lambda *k: sum(1 for _, s, _ in sts if s in k)
        missing = ", ".join(f"{g['station']} {g['lc_no']}" for g, s, _ in sts if s == "MISSING")
        late = ", ".join(f"{g['station']} {g['lc_no']} ({n.replace('uploaded ', '')})" for g, s, n in sts if s in ("LATE",))
        pend = all(s == "AWAITED" for _, s, _ in sts if s not in ("OK", "LATE", "S", "S-LATE"))
        ws.append([day.strftime("%d-%m-%Y"), cutoff_for(day).strftime("%d-%m-%Y %H:%M"), len(gates), cnt("OK"), cnt("LATE", "S-LATE"), cnt("S"),
                   ("awaited" if cnt("AWAITED") else cnt("MISSING")), missing or ("(cutoff not yet reached)" if cnt("AWAITED") else "-"), late or "-"])
        r = ws.max_row; ws.cell(r, 7).font = Font(bold=True, color="C00000")
        for c in ws[r]: c.alignment = wrap
    for col, w in zip("ABCDEFGHI", (12, 17, 8, 10, 10, 12, 10, 60, 50)): ws.column_dimensions[col].width = w
    ws.freeze_panes = "A6"
    # ---- sheet 2: gate x day matrix
    m = wb.create_sheet("Gate x day")
    m.append([f"Position as on {now:%d-%m-%Y %H:%M} hrs. {RULE_TEXT}"]); m.append(["OK = on time   LATE = after cutoff   MISSING = nothing uploaded   S = station uploaded but gate not identifiable   AWAITED = cutoff not reached"])
    m.append(["Station", "LC No", "AEN", "Section"] + [d.strftime("%d") for d in days] + ["On time", "Late", "Missing"])
    for c in m[3]: c.font = bold
    for g in gates:
        row = [g["station"], g["lc_no"], g["aen"], g["section"]]; tally = defaultdict(int); notes = []
        for d in days:
            s, n = status(g, d); row.append(s); tally[s] += 1; notes.append(n)
        row += [tally["OK"] + tally["S"], tally["LATE"] + tally["S-LATE"], tally["MISSING"]]; m.append(row); r = m.max_row
        for i, d in enumerate(days):
            c = m.cell(r, 5 + i); c.fill = PatternFill("solid", fgColor=F.get(c.value, "FFFFFF")); c.alignment = Alignment(horizontal="center")
            from openpyxl.comments import Comment
            if c.value in ("LATE", "S", "S-LATE"): c.comment = Comment(notes[i], "LC audit")
    for i in range(1, 5 + len(days) + 3): m.column_dimensions[get_column_letter(i)].width = 9 if 4 < i <= 4 + len(days) else 11
    m.freeze_panes = "E4"
    # ---- sheet 3: unresolved
    u = wb.create_sheet("Files not identified"); u.append(["Files whose station/gate/date could not be read from the name (ask S&T to use the standard name)"])
    for x in sorted(set(unresolved)): u.append([x])
    out = pathlib.Path(out); out.parent.mkdir(parents=True, exist_ok=True); wb.save(out)
    snap = HERE / "reports" / "snapshots"; snap.mkdir(parents=True, exist_ok=True)
    shutil.copy(out, snap / f"{out.stem}_as_on_{now:%Y%m%d-%H%M}.xlsx")
    return {d: {s: sum(1 for g in gates if status(g, d)[0] == s) for s in ("OK", "LATE", "MISSING", "S", "AWAITED")} for d in days}

if __name__ == "__main__":
    a = sys.argv
    res = main(a[1], a[2], int(a[3]), int(a[4]), int(a[5]) if len(a) > 5 else None)
    for d, c in res.items(): print(d.strftime("%d-%m"), c)
