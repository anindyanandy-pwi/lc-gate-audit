"""Build reports from data/calls/*.json (+ reviews):
  reports/exception_register.xlsx  - one row per finding (confirmed / pending / rejected), plus Calls and Files sheets
  reports/transcripts/<id>.html    - per-file transcript with flagged lines
Usage: python report.py [--confirmed-only]"""
import sys, json, glob, pathlib, html, datetime
from common import *
import openpyxl
from openpyxl.styles import PatternFill, Font, Alignment
from openpyxl.utils import get_column_letter

OUT = HERE / "reports"; (OUT / "transcripts").mkdir(parents=True, exist_ok=True)
RULE = {r["id"]: r for r in RULES["rules"]}

def load_all():
    docs = []
    for f in sorted(glob.glob(str(DATA / "calls" / "*.json"))):
        try: docs.append(json.loads(pathlib.Path(f).read_text(encoding="utf-8")))
        except Exception: pass
    return docs

def build(confirmed_only=False):
    docs = load_all(); reviews = load_json(REVIEWS, {})
    wb = openpyxl.Workbook()
    ws = wb.active; ws.title = "Exceptions"
    hdr = ["Date", "Station", "Gate(s)", "File", "Call", "Call type", "Time in clip", "Rule", "Rule text", "Severity", "Status", "Confidence",
           "Quote (original)", "Note", "Review", "Reviewer note", "File id"]
    ws.append(hdr)
    for d in docs:
        for c in d.get("calls", []):
            for f in c.get("findings", []):
                if f["status"] == "ok": continue
                key = f'{d["file_id"]}|{c["call_id"]}|{f["rule_id"]}'; rv = reviews.get(key, {})
                if confirmed_only and rv.get("decision") != "confirmed": continue
                if rv.get("decision") == "rejected" and confirmed_only: continue
                ws.append([d.get("date"), d.get("station"), ",".join(d.get("gates") or []), pathlib.Path(d["src"]).name, c["call_id"], c.get("type"),
                           f.get("t"), f["rule_id"], RULE.get(f["rule_id"], {}).get("text", ""), f.get("severity"), f["status"], f.get("confidence"),
                           f.get("quote", ""), f.get("note", ""), rv.get("decision", "pending"), rv.get("note", ""), d["file_id"]])
    fills = {"breach": "F8CBAD", "observation": "FFF2CC", "needs_listening": "DDEBF7"}
    for row in ws.iter_rows(min_row=2):
        col = fills.get(row[10].value)
        if col: row[10].fill = PatternFill("solid", fgColor=col)
    ws2 = wb.create_sheet("Calls"); ws2.append(["Date", "Station", "Gate(s)", "File", "Call", "Type", "Start", "End", "Verdict", "Train no (SM)", "Train no (GM)", "Summary", "File id"])
    for d in docs:
        for c in d.get("calls", []):
            v = c.get("verified", {})
            ws2.append([d.get("date"), d.get("station"), ",".join(d.get("gates") or []), pathlib.Path(d["src"]).name, c["call_id"], c.get("type"), c.get("start"), c.get("end"),
                        c.get("verdict"), v.get("sm_train_no"), v.get("gm_train_no"), c.get("summary"), d["file_id"]])
    ws3 = wb.create_sheet("Files"); ws3.append(["Date", "Station", "Gate(s)", "File", "Duration s", "Language", "Quality", "Calls", "Pass", "Fail", "Needs listening", "Breaches", "Model", "Notes", "File id"])
    for d in docs:
        s = d.get("summary", {})
        ws3.append([d.get("date"), d.get("station"), ",".join(d.get("gates") or []), pathlib.Path(d["src"]).name, d.get("duration"), d.get("language"), d.get("quality"),
                    s.get("calls"), s.get("pass"), s.get("fail"), s.get("needs_listening"), s.get("breaches"), d.get("model"), d.get("file_notes"), d["file_id"]])
    # station summary
    ws4 = wb.create_sheet("By station"); ws4.append(["Station", "Files", "Calls", "Pass", "Fail", "Pass %", "Breaches"])
    agg = {}
    for d in docs:
        a = agg.setdefault(d.get("station") or "?", [0, 0, 0, 0, 0]); s = d.get("summary", {})
        a[0] += 1; a[1] += s.get("calls", 0); a[2] += s.get("pass", 0); a[3] += s.get("fail", 0); a[4] += s.get("breaches", 0)
    for st, a in sorted(agg.items()):
        ws4.append([st, a[0], a[1], a[2], a[3], round(100 * a[2] / a[1]) if a[1] else None, a[4]])
    for w in (ws, ws2, ws3, ws4):
        for c in w[1]: c.font = Font(bold=True)
        w.freeze_panes = "A2"
        for i, col in enumerate(w.columns, 1):
            w.column_dimensions[get_column_letter(i)].width = min(60, max(10, max(len(str(c.value or "")) for c in col) + 2))
    name = OUT / ("exception_register_confirmed.xlsx" if confirmed_only else "exception_register.xlsx"); wb.save(name)
    for d in docs: transcript_html(d, reviews)
    return name, len(docs)

def transcript_html(d, reviews):
    rows = []
    for c in d.get("calls", []):
        flagged = {f.get("t") for f in c.get("findings", []) if f["status"] != "ok"}
        rows.append(f"<h3>{c['call_id']} · {html.escape(str(c.get('type')))} · {c.get('start')}–{c.get('end')} · gate {html.escape(str(c.get('gate_mentioned')))} · "
                    f"<span class='v {c.get('verdict')}'>{c.get('verdict')}</span></h3><p class=sum>{html.escape(str(c.get('summary') or ''))}</p><table>")
        for u in c.get("utterances", []):
            cls = "flag" if u.get("t") in flagged else ""
            rows.append(f"<tr class='{cls}'><td class=t>{u.get('t')}</td><td class=s>{u.get('speaker')}</td><td>{html.escape(u.get('text',''))}</td><td class=en>{html.escape(u.get('en',''))}</td></tr>")
        rows.append("</table><ul class=f>")
        for f in c.get("findings", []):
            if f["status"] == "ok": continue
            key = f'{d["file_id"]}|{c["call_id"]}|{f["rule_id"]}'; rv = reviews.get(key, {}).get("decision", "pending")
            rows.append(f"<li class='{f['status']}'><b>{f['rule_id']}</b> {html.escape(RULE.get(f['rule_id'],{}).get('text',''))} — <i>{f['status']}</i> ({f.get('confidence')}) @{f.get('t')}: {html.escape(str(f.get('note','')))} <span class=rv>[{rv}]</span></li>")
        rows.append("</ul>")
    page = f"""<!doctype html><meta charset=utf-8><title>{html.escape(pathlib.Path(d['src']).name)}</title>
<style>body{{font-family:Segoe UI,Nirmala UI,Arial;margin:16px;max-width:1100px}} table{{border-collapse:collapse;width:100%}} td{{padding:3px 6px;border-bottom:1px solid #eee;vertical-align:top}}
.t{{color:#888;width:50px}} .s{{font-weight:bold;width:40px}} .en{{color:#555;font-size:13px}} tr.flag td{{background:#fff3cd}} .v{{padding:2px 8px;border-radius:8px;color:#fff}}
.pass{{background:#2e7d32}} .fail{{background:#c62828}} .needs_listening{{background:#f9a825}} .not_applicable{{background:#777}} .sum{{color:#444}}
li.breach{{color:#b00}} li.observation{{color:#8a6d00}} li.needs_listening{{color:#1565c0}} .rv{{color:#888}}</style>
<h2>{html.escape(pathlib.Path(d['src']).name)}</h2><p>{d.get('date')} · {d.get('station')} · gates {', '.join(d.get('gates') or [])} · {d.get('duration')} s · {d.get('language')} · quality {d.get('quality')} · {html.escape(str(d.get('file_notes') or ''))}</p>
<audio controls src="../../data/wav/{d['file_id']}.wav"></audio>{''.join(rows)}"""
    (OUT / "transcripts" / f"{d['file_id']}.html").write_text(page, encoding="utf-8")

if __name__ == "__main__":
    name, n = build("--confirmed-only" in sys.argv); print(f"{name.name}: {n} files")
