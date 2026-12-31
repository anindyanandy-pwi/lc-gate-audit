"""Review screen for SOP exceptions.   python review_app.py   ->  http://127.0.0.1:5055
Main page = list of exceptions (breaches) grouped by call, each with plain-language reason, a play button that jumps to the moment,
and Confirm / Not a breach buttons. Your decisions are saved in data/reviews.json and used by the Excel register."""
import json, glob, pathlib, datetime, html
from flask import Flask, request, jsonify, send_from_directory
from common import *
from identify import identify, folder_day_from

app = Flask(__name__)
RULE = {r["id"]: r for r in RULES["rules"]}
CALL_TYPE = {"advice": "Advice call &mdash; SM tells gateman to close the gate", "closure": "Closure call &mdash; gateman reports gate closed",
             "opening": "Gate opening", "other": "Other talk"}
DECISION = {"confirmed": "Confirmed breach", "rejected": "Not a breach", "listen": "Need to listen again"}
esc = lambda s: html.escape(str(s if s is not None else ""))

def secs(t):
    try: m, s = str(t).split(":"); return int(m) * 60 + int(s)
    except Exception: return 0

def plain(note):
    return (note or "").replace("GM ", "Gateman ").replace("SM ", "Station Master ").replace("GM's", "Gateman's")

def docs():
    out = []
    for f in sorted(glob.glob(str(DATA / "calls" / "*.json"))):
        try: d = json.loads(pathlib.Path(f).read_text(encoding="utf-8"))
        except Exception: continue
        if not d.get("date") or d["date"] == "None":
            p = pathlib.PurePath(d["src"].replace("\\", "/"))
            r = identify(d["src"], folder_day_from(p.parent.parts), name=d.get("drive_name") or p.name)
            d["date"] = str(r["date"]) if r["date"] else ""
        d["name"] = d.get("drive_name") or pathlib.PurePath(d["src"].replace("\\", "/")).name
        out.append(d)
    return out

def ddmmyyyy(iso):
    try: return datetime.date.fromisoformat(iso).strftime("%d-%m-%Y")
    except Exception: return iso or "date ?"

CSS = """<style>
body{font-family:'Segoe UI','Nirmala UI',Arial;margin:0;background:#f3f4f6;color:#222}
.top{background:#1f2937;color:#fff;padding:10px 20px;display:flex;gap:22px;align-items:center;position:sticky;top:0;z-index:5}
.top a{color:#cbd5e1;text-decoration:none}.top a.on{color:#fff;font-weight:600;border-bottom:2px solid #60a5fa}
.wrap{max-width:1150px;margin:auto;padding:16px}
.help{background:#eef6ff;border:1px solid #bfdbfe;border-radius:8px;padding:10px 14px;margin-bottom:12px;font-size:14px;line-height:1.5}
.stats{display:flex;gap:10px;flex-wrap:wrap;margin:10px 0}.stat{background:#fff;border:1px solid #e5e7eb;border-radius:8px;padding:8px 14px;min-width:120px}
.stat b{font-size:22px;display:block}.stat span{font-size:12px;color:#555}
form.f{background:#fff;border:1px solid #e5e7eb;border-radius:8px;padding:10px;display:flex;gap:10px;flex-wrap:wrap;align-items:end}
form.f label{font-size:12px;color:#555;display:flex;flex-direction:column;gap:3px} form.f select,form.f input{padding:4px}
.card{background:#fff;border:1px solid #e5e7eb;border-left:5px solid #dc2626;border-radius:8px;margin:14px 0;padding:12px 14px}
.card.done{border-left-color:#16a34a}
.hdr{display:flex;flex-wrap:wrap;gap:6px 16px;align-items:baseline}.hdr .t{font-weight:600;font-size:16px}.hdr .m{color:#555;font-size:13px}
.sum{color:#444;font-size:13px;margin:4px 0 8px}
.br{display:grid;grid-template-columns:1fr auto;gap:6px 12px;padding:8px 10px;margin:6px 0;border-radius:6px;background:#fef2f2;border:1px solid #fecaca}
.br.obs{background:#fffbeb;border-color:#fde68a}.br.confirmed{background:#fee2e2;border-color:#ef4444}.br.rejected{background:#f0fdf4;border-color:#86efac}.br.listen{background:#eff6ff;border-color:#93c5fd}
.br .what{font-weight:600}.br .why{font-size:13px;color:#444}.br .act{display:flex;gap:6px;align-items:center;flex-wrap:wrap;justify-content:flex-end}
button{padding:5px 10px;border-radius:5px;border:1px solid #9ca3af;background:#fff;cursor:pointer;font-size:13px}
button.play{border-color:#2563eb;color:#2563eb}button.yes{border-color:#dc2626;color:#dc2626}button.no{border-color:#16a34a;color:#16a34a}
button.sel.yes{background:#dc2626;color:#fff}button.sel.no{background:#16a34a;color:#fff}button.sel.lis{background:#2563eb;color:#fff}
.state{font-size:12px;color:#555;min-width:120px;text-align:right}
details{margin-top:8px}summary{cursor:pointer;color:#2563eb;font-size:13px}
table.tr{border-collapse:collapse;width:100%;margin-top:6px;font-size:14px}table.tr td{padding:4px 6px;border-bottom:1px solid #f0f0f0;vertical-align:top}
td.tm{color:#2563eb;cursor:pointer;white-space:nowrap}td.sp{font-weight:600;white-space:nowrap}td.en{color:#666;font-size:13px}
audio{width:100%;margin-top:8px;height:32px}
table.files{border-collapse:collapse;width:100%;background:#fff}table.files td,table.files th{padding:6px 8px;border-bottom:1px solid #eee;text-align:left;font-size:14px}
table.files th{background:#f9fafb;font-size:12px;color:#444}.num{text-align:center}
.empty{background:#fff;padding:30px;text-align:center;border-radius:8px;color:#555}
</style>"""

def topbar(active):
    a = lambda k: "on" if k == active else ""
    return (f"<div class=top><b>LC Gate SOP Review</b><a class='{a('ex')}' href='/'>Exceptions to review</a>"
            f"<a class='{a('files')}' href='/files'>All files</a><a href='/reports' title='Rebuild the Excel register with your decisions'>Build Excel reports</a></div>")

@app.route("/")
def exceptions():
    ds = docs(); rv = load_json(REVIEWS, {})
    q = request.args; status = q.get("status", "pending"); station = q.get("station", ""); obs = q.get("obs") == "1"
    dfrom, dto = q.get("from", ""), q.get("to", "")
    stations = sorted({d.get("station") or "?" for d in ds})
    n_calls = n_bad = n_pend = n_conf = n_rej = 0; cards = []
    for d in sorted(ds, key=lambda d: (d.get("date") or "", d["name"]), reverse=True):
        for c in d.get("calls", []):
            n_calls += 1
            items = [f for f in c.get("findings", []) if f["status"] == "breach" or (obs and f["status"] in ("observation", "needs_listening"))]
            if any(f["status"] == "breach" for f in c.get("findings", [])): n_bad += 1
            for f in c.get("findings", []):
                if f["status"] != "breach": continue
                dec = rv.get(f'{d["file_id"]}|{c["call_id"]}|{f["rule_id"]}', {}).get("decision")
                n_pend += dec is None; n_conf += dec == "confirmed"; n_rej += dec == "rejected"
            if not items: continue
            if station and (d.get("station") or "?") != station: continue
            if dfrom and (d.get("date") or "") < dfrom: continue
            if dto and (d.get("date") or "") > dto: continue
            decs = [rv.get(f'{d["file_id"]}|{c["call_id"]}|{f["rule_id"]}', {}).get("decision") for f in items]
            if status == "pending" and all(decs): continue
            if status == "confirmed" and "confirmed" not in decs: continue
            if status == "rejected" and "rejected" not in decs: continue
            cards.append(card(d, c, items, rv))
    opts = "".join(f"<option {'selected' if s == station else ''}>{esc(s)}</option>" for s in stations)
    sopt = lambda v, t: f"<option value='{v}' {'selected' if v == status else ''}>{t}</option>"
    filt = (f"<form class=f method=get><label>Status<select name=status>{sopt('pending','Waiting for my review')}{sopt('confirmed','Confirmed by me')}"
            f"{sopt('rejected','Rejected by me')}{sopt('all','All')}</select></label><label>Station<select name=station><option value=''>All stations</option>{opts}</select></label>"
            f"<label>From date<input type=date name=from value='{esc(dfrom)}'></label><label>To date<input type=date name=to value='{esc(dto)}'></label>"
            f"<label><span><input type=checkbox name=obs value=1 {'checked' if obs else ''}> also show minor observations</span></label><button>Apply</button></form>")
    stats = (f"<div class=stats><div class=stat><b>{n_calls}</b><span>calls checked</span></div><div class=stat><b>{n_bad}</b><span>calls with SOP breaches</span></div>"
             f"<div class=stat><b>{n_pend}</b><span>breaches waiting for your review</span></div><div class=stat><b>{n_conf}</b><span>confirmed by you</span></div>"
             f"<div class=stat><b>{n_rej}</b><span>rejected by you (not a breach)</span></div></div>")
    help_ = ("<div class=help><b>How to review:</b> each box below is one phone call between a Station Master and a Gateman in which the tool found an SOP breach. "
             "For every red line, press <b>&#9654; Play</b> to hear that moment, then press <b>Confirm breach</b> if it really happened, or <b>Not a breach</b> if the tool got it wrong. "
             "Only confirmed breaches go into <i>exception_register_confirmed.xlsx</i> (menu: Build Excel reports). Open <i>Show full conversation</i> to read the whole call.</div>")
    body = "".join(cards) or "<div class=empty>Nothing to review for this selection.</div>"
    return f"<!doctype html><meta charset=utf-8><title>SOP exceptions</title>{CSS}{topbar('ex')}<div class=wrap>{help_}{stats}{filt}{body}</div>{JS}"

def card(d, c, items, rv):
    fid = d["file_id"]; v = c.get("verified") or {}; aid = f"a-{fid}-{c['call_id']}"
    train = v.get("sm_train_no") or v.get("gm_train_no") or (c.get("extracted") or {}).get("train_number_SM") or "not heard"
    gate = c.get("gate_mentioned") or ", ".join(d.get("gates") or []) or "?"
    rows = []
    for f in items:
        key = f'{fid}|{c["call_id"]}|{f["rule_id"]}'; dec = rv.get(key, {}).get("decision", ""); r = RULE.get(f["rule_id"], {})
        cls = ("obs " if f["status"] != "breach" else "") + dec
        kind = "" if f["status"] == "breach" else (" (minor observation)" if f["status"] == "observation" else " (tool unsure &mdash; please listen)")
        sel = lambda x: "sel" if dec == x else ""
        rows.append(f"<div class='br {cls}' id='{esc(key)}'><div><div class=what>{esc(r.get('title', f['rule_id']))}{kind}</div>"
                    f"<div class=why>{esc(plain(f.get('note')))}</div><div class=why style='color:#888'>SOP: {esc(r.get('text',''))}</div></div>"
                    f"<div class=act><button class=play onclick=\"play('{aid}',{secs(f.get('t'))})\">&#9654; Play {esc(f.get('t'))}</button>"
                    f"<button class='yes {sel('confirmed')}' onclick=\"dec(this,'{esc(key)}','confirmed')\">Confirm breach</button>"
                    f"<button class='no {sel('rejected')}' onclick=\"dec(this,'{esc(key)}','rejected')\">Not a breach</button>"
                    f"<button class='lis {sel('listen')}' onclick=\"dec(this,'{esc(key)}','listen')\" title='Mark to listen again later'>?</button>"
                    f"<span class=state>{DECISION.get(dec, 'not reviewed yet')}</span></div></div>")
    conv = "".join(f"<tr><td class=tm onclick=\"play('{aid}',{secs(u.get('t'))})\">&#9654; {esc(u.get('t'))}</td><td class=sp>{'Station Master' if u.get('speaker')=='SM' else 'Gateman' if u.get('speaker')=='GM' else '?'}</td>"
                   f"<td>{esc(u.get('text'))}</td><td class=en>{esc(u.get('en'))}</td></tr>" for u in c.get("utterances", []))
    all_done = all(rv.get(f'{fid}|{c["call_id"]}|{f["rule_id"]}', {}).get("decision") for f in items)
    return (f"<div class='card {'done' if all_done else ''}'><div class=hdr><span class=t>{ddmmyyyy(d.get('date'))} &middot; {esc(d.get('station'))} &middot; LC {esc(gate)} &middot; Train {esc(train)}</span>"
            f"<span class=m>{CALL_TYPE.get(c.get('type'), esc(c.get('type')))} &middot; at {esc(c.get('start'))}&ndash;{esc(c.get('end'))} in file <i>{esc(d['name'])}</i></span></div>"
            f"<div class=sum>{esc(c.get('summary'))}</div>{''.join(rows)}"
            f"<audio id='{aid}' controls preload=none src='/audio/{fid}'></audio>"
            f"<details><summary>Show full conversation</summary><table class=tr>{conv}</table></details></div>")

JS = """<script>
function play(id,s){document.querySelectorAll('audio').forEach(a=>{if(a.id!==id)a.pause()});const a=document.getElementById(id);
 const go=()=>{a.currentTime=Math.max(0,s-2);a.play();};if(a.readyState>0)go();else{a.addEventListener('loadedmetadata',go,{once:true});a.load();}}
function dec(btn,key,d){fetch('/review',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({key:key,decision:d})})
 .then(r=>r.json()).then(j=>{const row=document.getElementById(key);row.classList.remove('confirmed','rejected','listen');row.classList.add(d);
 row.querySelectorAll('button.yes,button.no,button.lis').forEach(b=>b.classList.remove('sel'));btn.classList.add('sel');
 row.querySelector('.state').textContent={confirmed:'Confirmed breach',rejected:'Not a breach',listen:'Need to listen again'}[d];});}
</script>"""

@app.route("/files")
def files():
    ds = docs(); rv = load_json(REVIEWS, {}); rows = []
    for d in sorted(ds, key=lambda d: (d.get("date") or "", d["name"]), reverse=True):
        calls = d.get("calls", []); ok = sum(c.get("verdict") == "pass" for c in calls); bad = sum(c.get("verdict") == "fail" for c in calls)
        unsure = sum(c.get("verdict") == "needs_listening" for c in calls)
        pend = sum(1 for c in calls for f in c.get("findings", []) if f["status"] == "breach" and f'{d["file_id"]}|{c["call_id"]}|{f["rule_id"]}' not in rv)
        rows.append(f"<tr><td>{ddmmyyyy(d.get('date'))}</td><td>{esc(d.get('station'))}</td><td>{esc(', '.join(d.get('gates') or []))}</td>"
                    f"<td><a href='/?status=all&station={esc(d.get('station'))}&from={esc(d.get('date'))}&to={esc(d.get('date'))}'>{esc(d['name'])}</a></td>"
                    f"<td class=num>{round(d.get('duration') or 0)} s</td><td class=num>{len(calls)}</td><td class=num>{ok}</td><td class=num>{bad}</td><td class=num>{unsure}</td><td class=num>{pend}</td></tr>")
    return (f"<!doctype html><meta charset=utf-8><title>All files</title>{CSS}{topbar('files')}<div class=wrap>"
            "<div class=help>Every processed recording. Click a file name to see its exceptions.</div><table class=files><tr><th>Date</th><th>Station</th><th>Gate(s)</th><th>Recording</th>"
            "<th>Length</th><th>Calls found</th><th>Calls OK</th><th>Calls with breach</th><th>Calls unclear</th><th>Breaches not yet reviewed</th></tr>"
            f"{''.join(rows)}</table></div>")

@app.route("/review", methods=["POST"])
def review():
    j = request.get_json(); rv = load_json(REVIEWS, {})
    rv[j["key"]] = {"decision": j["decision"], "note": j.get("note", ""), "at": datetime.datetime.now().isoformat(timespec="seconds")}
    save_json(REVIEWS, rv); return jsonify(ok=True)

@app.route("/audio/<fid>")
def audio(fid): return send_from_directory(DATA / "wav", f"{fid}.wav")

@app.route("/reports")
def reports():
    import report; report.build(); report.build(confirmed_only=True)
    return (f"<!doctype html><meta charset=utf-8>{CSS}{topbar('')}<div class=wrap><div class=help>Excel reports rebuilt in <code>{esc(HERE / 'reports')}</code>:<br>"
            "&bull; <b>exception_register_confirmed.xlsx</b> &mdash; only the breaches you confirmed<br>&bull; <b>exception_register.xlsx</b> &mdash; everything the tool found, with your decision in the Review column</div></div>")

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5055, debug=False)
