"""Cloud daily run (GitHub Actions or any PC). Everything is stored in your Google Drive / Google Sheet (see gstore.py).
  python cloud_run.py                         -> yesterday + any unprocessed clips of the last `cloud_backlog_days` days
  python cloud_run.py --dates 05-11-2026      -> one date;  --dates 01-11-2026:05-11-2026 -> range
  python cloud_run.py --reevaluate            -> re-check all stored calls against the current rules.yaml (no AI cost)
  python cloud_run.py --coverage-only         -> only refresh the upload-position report
  python cloud_run.py --dates 05-11-2026 --force -> full re-transcribe of those dates (uses Gemini credit)
Each run also re-transcribes clips a reviewer marked "I can hear it - recheck" (Files tab audio_decision = ok_recheck)."""
import sys, re, json, datetime, pathlib, tempfile, subprocess, argparse, traceback, collections, hashlib
from common import *
import gstore
from drive_sync import walk, AUDIO_EXT, safe_name, date_of
from evaluate import evaluate_file, SOP2_DEFAULT, SOP3_DEFAULT, DIGIT_MAP

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
RULE = {r["id"]: r for r in RULES["rules"]}
CALL_TYPE = {"advice": "Advice (SM asks gateman to close gate)", "closure": "Closure (gateman reports gate closed)", "opening": "Gate opening", "other": "Other"}
EXC_HDR = ["key", "date", "station", "lc", "train", "call_type", "call_start", "call_end", "rule_id", "rule_title", "detail", "sop", "status",
           "flag_time", "file_id", "call_id", "recording", "summary", "decision", "reviewer", "reviewer_designation", "reviewer_email", "reviewed_at", "review_note", "override_count", "override_reason",
           "reason_cat", "auto_fix", "sample_check", "withdrawn_at", "gate_spoken"]
REVIEW_COLS = ["decision", "reviewer", "reviewer_designation", "reviewer_email", "reviewed_at", "review_note", "override_count", "override_reason", "reason_cat",
               "auto_fix", "sample_check"]
PN_HDR = ["file_id", "call_id", "date", "station", "lc", "recording", "seq", "time", "time_src", "type", "train", "dir", "sm_pn", "gm_pn", "lv"]
CALL_HDR = ["file_id", "call_id", "date", "station", "lc", "recording", "type", "start", "end", "verdict", "train", "summary", "utterances", "checklist", "gate_spoken", "type_ai", "corrected_by", "checked_at"]
AUDIO_COLS = ["audio_decision", "audio_reviewer", "audio_designation", "audio_email", "audio_reviewed_at"]
FILE_HDR = ["file_id", "date", "station", "gates", "recording", "drive_id", "uploaded_at", "duration_s", "calls", "pass", "fail", "needs_listening",
            "breaches", "quality", "model", "status", "error", "processed_at", "audio_flag", "audio_guess", "listen_v", "sop_version"] + AUDIO_COLS
UNMATCHED_HDR = ["drive_id", "file_id", "name", "folder", "uploaded_at", "date", "station", "gates", "problem"]
SOP_TABLE = []      # rows of the SOP tab (portal), oldest first: effective_from + settings
ASSIGN = {}         # drive_id -> {date, station, gates} set by a reviewer in the portal

def load_sop(rows):
    out = []
    for r in rows:
        try: st = json.loads(r.get("settings") or "{}")
        except Exception: st = {}
        if str(r.get("status") or "approved").lower() != "approved": continue      # proposals waiting for the super-admin are not in force
        ver = int(st.get("version") or 2); base = SOP3_DEFAULT if ver == 3 else SOP2_DEFAULT
        if r.get("effective_from"): out.append({"effective_from": str(r["effective_from"])[:10], **base, **st, "items": {**base["items"], **(st.get("items") or {})}, "version": ver})
    return sorted(out, key=lambda x: x["effective_from"])

def sop_for(day):
    """SOP in force for a recording day (ISO). None = the old SOP."""
    day = str(day or "")[:10]; cur = None
    for x in SOP_TABLE:
        if day and x["effective_from"] <= day: cur = x
    return cur

def evaluate(d):
    return evaluate_file(d, sop_for(d.get("date")))

def load_assign(corr):
    a = {}
    for r in corr:
        if r.get("kind") != "assign": continue
        try: v = json.loads(r.get("value") or "{}")
        except Exception: continue
        if v.get("drive_id"): a[v["drive_id"]] = v
    return a

def ident_x(x):
    """identify() for a Drive listing entry, with the reviewer's assignment (portal) on top."""
    from identify import identify, folder_day_from
    r = dict(identify(x["rel"] + x["name"], folder_day_from(tuple(p for p in x["rel"].strip("/").split("/") if p)), name=x["name"]))
    a = ASSIGN.get(x.get("id"))
    if a:
        if a.get("date"):
            try: r["date"] = datetime.date.fromisoformat(a["date"][:10])
            except ValueError: pass
        if a.get("station"): r["station"] = a["station"]
        if a.get("gates"): r["gates"] = [g.strip() for g in str(a["gates"]).split(",") if g.strip()]
        r["ambiguous"] = not (r.get("station") and r.get("gates")); r["assigned"] = True
    return r

def assign_doc(d, x):
    """Put a reviewer's gate / date assignment onto a processed recording."""
    a = ASSIGN.get((x or {}).get("id") or d.get("drive_id"))
    if not a: return
    if a.get("date"): d["date"] = a["date"][:10]
    if a.get("station"): d["station"] = a["station"]
    if a.get("gates"): d["gates"] = [g.strip() for g in str(a["gates"]).split(",") if g.strip()]
    d["assigned_by"] = a.get("by", "")

def audio_guess(d):
    """Tool's first guess for a clip it could not use: 'empty' (nothing / almost nothing recorded, or cut off) or 'unclear'."""
    if not audio_flag(d): return ""
    q = str(d.get("quality") or "").lower(); dur = float(d.get("duration") or 0)
    words = sum(len(str(sg.get("text") or "").split()) for sg in d.get("sarvam") or [])
    utt = sum(len(c.get("utterances") or []) for c in d.get("calls") or [])
    return "empty" if q in ("silent", "truncated") or dur < 8 or words < 4 or utt < 2 else "unclear"

UPLOAD_HDR = ["drive_id", "recording_date", "station", "gates", "name", "uploaded_at", "cutoff", "on_time", "file_id"]
GATE_HDR = ["sl", "lc_no", "aen", "section", "station", "location"]

def log(*a): print(*a, flush=True)

def parse_dates(s):
    if not s: return None
    def p(x): return datetime.datetime.strptime(x.strip(), "%d-%m-%Y").date()
    if ":" in s:
        a, b = sorted(map(p, s.split(":"))); return {a + datetime.timedelta(days=i) for i in range((b - a).days + 1)}
    return {p(x) for x in s.split(",")}

def plain(n): return (n or "").replace("GM ", "Gateman ").replace("SM ", "Station Master ").replace("GM's", "Gateman's")

def exception_rows(d):
    rows = []
    for c in d.get("calls", []):
        v = c.get("verified") or {}
        for f in c.get("findings", []):
            if f["status"] not in ("breach", "needs_listening"): continue
            rows.append({"key": f'{d["file_id"]}|{c["call_id"]}|{f["rule_id"]}', "date": d.get("date"), "station": d.get("station"),
                         "lc": ", ".join(d.get("gates") or []) or c.get("gate_mentioned") or "", "gate_spoken": c.get("gate_mentioned") or "", "train": v.get("sm_train_no") or v.get("gm_train_no") or "",
                         "call_type": CALL_TYPE.get(c.get("type"), c.get("type")), "call_start": c.get("start"), "call_end": c.get("end"),
                         "rule_id": f["rule_id"], "rule_title": RULE.get(f["rule_id"], {}).get("title", f["rule_id"]), "detail": plain(f.get("note")),
                         "sop": RULE.get(f["rule_id"], {}).get("text", ""), "status": f["status"], "flag_time": f.get("t"),
                         "file_id": d["file_id"], "call_id": c["call_id"], "recording": d.get("drive_name") or pathlib.Path(d["src"]).name,
                         "summary": c.get("summary")})
    return rows

def _yn(x): return None if x is None else (1 if x else 0)

def checklist(c):
    """SOP items per call: [item, first speaker ok, what they said, second speaker ok, what they said]. Advice: SM first; closure: gateman first."""
    v = c.get("verified") or {}; x = c.get("extracted") or {}; chk = RULES.get("item_checks", {}); typ = c.get("type")
    if v.get("sop") == 3:   # SOP 3 (Railway Board 10.11.2026): one speaker per row; "(noted)" rows are not counted
        rows = []; pn = v.get("pn_both") or []
        def pnrow(lbl, spk, rid):
            n = (x.get("pn_SM_given") if spk == "SM" else x.get("pn_GM_given")) or ""
            f = next((f for f in c.get("findings", []) if f["rule_id"] == rid), None)
            ok = None if not f or f["status"] == "needs_listening" else f["status"] == "ok"
            return [lbl, _yn(ok), str(n), None, ""]
        rep = ["Private number said back (noted)", _yn(v.get("pn_repeat_ok")), "", None, v.get("pn_repeat_note") or ""]
        if typ == "advice":
            num = v.get("sm_train_no") or ""
            rows.append(["Train number" + (" (goods: not required)" if v.get("goods") else ""), _yn(bool(num) or bool(v.get("goods"))), num, None, ""])
            rows.append(["Line (UP/DN or line name)", _yn(v.get("sm_line2")), x.get("direction_SM") or x.get("line_SM") or "", None, ""])
            rows.append(["Time (noted)", _yn(v.get("sm_time")), x.get("time_SM") or "", None, ""])
            rows.append(pnrow("SM's private number", "SM", "T2")); rows.append(rep)
            first = "SM"
        elif typ == "closure":
            rows.append(["Gate closed said", _yn(v.get("gm_closed")), "", None, ""])
            rows.append(pnrow("Gateman's private number", "GM", "T5"))
            num = v.get("gm_train_no") or ""
            rows.append(["Train number (noted)", _yn(bool(num) or bool(v.get("goods"))), num, None, ""])
            rows.append(["Line (noted)", _yn(v.get("gm_line2")), x.get("direction_GM") or x.get("line_GM") or "", None, ""])
            rows.append(["Time (noted)", _yn(v.get("gm_time")), x.get("time_GM") or "", None, ""])
            rows.append(rep); first = "GM"
        elif typ == "opening":
            tp = next((f for f in c.get("findings", []) if f["rule_id"] == "T6"), None)
            rows.append(["All trains passed completely", None if not tp or tp["status"] == "needs_listening" else _yn(tp["status"] == "ok"), x.get("trains_passed_quote") or "", None, ""])
            rows.append(["Gateman's private number (asking to open)", _yn(bool(re.sub(r"\D", "", str(x.get("pn_GM_given") or "")))), str(x.get("pn_GM_given") or ""), None, ""])
            rows.append(["SM's private number (authorising)", _yn(bool(re.sub(r"\D", "", str(x.get("pn_SM_given") or "")))), str(x.get("pn_SM_given") or ""), None, ""])
            rows.append(rep); first = "GM"
        else:
            rows.append(["Private numbers given by both", _yn(len(pn) >= 2), ", ".join(pn), None, ""]); rows.append(rep); first = "SM"
        return json.dumps({"first": first, "sop": 3, "rows": rows}, ensure_ascii=False)
    if v.get("sop") == 2:   # new SOP: only the caller gives the details; private numbers in every call
        rows = []; first = "SM" if typ == "advice" else "GM"; pre = "sm" if typ == "advice" else "gm"
        if typ in ("advice", "closure"):
            num = v.get(f"{pre}_train_no") or ""
            rows.append(["Train number" + (" (goods: not required)" if v.get("goods") else ""), _yn(bool(num) or bool(v.get("goods"))), num, None, ""])
            rows.append(["Line (UP/DN or line name)", _yn(v.get(f"{pre}_line2")), x.get("direction_" + first) or x.get("line_" + first) or "", None, ""])
            rows.append(["Time", _yn(v.get(f"{pre}_time")), x.get("time_" + first) or "", None, ""])
        pn = v.get("pn_both") or []
        rows.append(["Private numbers (exact repeat)", _yn(v.get("pn_ok")), ", ".join(pn), _yn(v.get("pn_ok")), v.get("pn_note") or ""])
        return json.dumps({"first": first if typ in ("advice", "closure") else "SM", "sop": 2, "rows": rows}, ensure_ascii=False)
    on = lambda k: chk.get(k, True) is not False
    nm = "Train name (not counted)" if chk.get("train_name") == "observation" else "Train name"
    rows = []
    if typ == "advice":
        if on("train_number"):
            gm_ok = bool(v.get("gm_train_no")) and (not v.get("sm_train_no") or v.get("gm_train_no") == v.get("sm_train_no"))
            rows.append(["Train number", _yn(bool(v.get("sm_train_no"))), v.get("sm_train_no") or "", _yn(gm_ok), v.get("gm_train_no") or ""])
        if on("train_name"): rows.append([nm, _yn(v.get("sm_name")), x.get("train_name_SM") or "", _yn(v.get("gm_name")), x.get("train_name_GM") or ""])
        if on("direction"): rows.append(["Direction UP/DN", _yn(v.get("sm_dir")), x.get("direction_SM") or "", _yn(v.get("gm_dir")), x.get("direction_GM") or ""])
        if on("line"): rows.append(["Line", _yn(v.get("sm_line")), "", _yn(v.get("gm_line")), ""])
    elif typ == "closure":
        rows.append(["Gate closed", _yn(v.get("gm_closed")), "", _yn(v.get("sm_closed_ack")), ""])
        if on("train_number"): rows.append(["Train number", _yn(bool(v.get("gm_train_no"))), v.get("gm_train_no") or "", _yn(bool(v.get("sm_train_no"))), v.get("sm_train_no") or ""])
        if on("train_name"): rows.append([nm, _yn(v.get("gm_name")), x.get("train_name_GM") or "", None, ""])
        if on("direction"): rows.append(["Direction UP/DN", _yn(v.get("gm_dir")), x.get("direction_GM") or "", None, ""])
    else:
        return ""
    pn = v.get("pn_both") or []
    rows.append(["Private numbers", _yn(len(pn) >= 2), ", ".join(pn) if pn else "", None, "repeated by both" if len(pn) >= 2 else ("only " + pn[0] if pn else "")])
    return json.dumps({"first": "SM" if typ == "advice" else "GM", "rows": rows}, ensure_ascii=False)

def apply_corrections(d, corr):
    """Reviewer corrections (Corrections tab) on top of the AI's transcript. Idempotent: always starts from the AI's own labels.
    kind speaker: one line's speaker (matched by line number and time); swap: flip SM/Gateman for the whole call; type: the call's type."""
    mine = [r for r in corr if r.get("file_id") == d.get("file_id")]
    if not mine: return False
    for c in d.get("calls", []):
        us = c.get("utterances") or []
        for u in us: u.setdefault("speaker_ai", u.get("speaker"))
        c.setdefault("type_ai", c.get("type"))
        x = c.get("extracted") or {}; c.setdefault("extracted_ai", dict(x))
        for u in us: u["speaker"] = u["speaker_ai"]
        c["type"] = c["type_ai"]; c["extracted"] = dict(c["extracted_ai"]); c.pop("corrected_by", None); c.pop("train_kind_override", None)
        rs = [r for r in mine if r.get("call_id") == c.get("call_id")]
        for r in rs:
            k = r.get("kind")
            if k == "swap":
                for u in us: u["speaker"] = {"SM": "GM", "GM": "SM"}.get(u.get("speaker"), u.get("speaker"))
            elif k == "speaker" and r.get("value") in ("SM", "GM"):
                try: i = int(float(r.get("idx")))
                except (TypeError, ValueError): continue
                if not (0 <= i < len(us) and (not r.get("t") or us[i].get("t") == r.get("t"))):
                    i = next((j for j, u in enumerate(us) if r.get("t") and u.get("t") == r.get("t")), -1)
                if i >= 0: us[i]["speaker"] = r["value"]
            elif k == "type" and r.get("value") in ("advice", "closure", "opening", "other"):
                c["type"] = r["value"]
            elif k == "train_kind" and r.get("value") in ("scheduled", "goods"):
                c["train_kind_override"] = r["value"]
        if rs:
            c["corrected_by"] = rs[-1].get("by_name", "")
            if any(u.get("speaker") != u.get("speaker_ai") for u in us):
                # the AI split train details by who it thought spoke; pool them and let the transcript text decide who said what
                for f in ("train_number", "train_name", "direction"):
                    val = c["extracted_ai"].get(f + "_SM") or c["extracted_ai"].get(f + "_GM")
                    if val: c["extracted"][f + "_SM"] = c["extracted"][f + "_GM"] = val
    return True

def audio_flag(d):
    """'unclear' when the tool could not make out the recording (reviewer must confirm before it goes in the letter)."""
    q = str(d.get("quality") or "").lower()
    if q in ("poor", "silent") or not d.get("calls"): return "unclear"
    return ""

def apply_fixes(rows, fixes):
    """Approved learned fixes (Learned tab): unreviewed flags matching rule + station + gate are auto-cleared; 1 in 10 kept as a spot-check."""
    for r in rows:
        if r.get("decision") or r.get("status") == "withdrawn": continue
        r["auto_fix"] = ""; r["sample_check"] = ""
        for f in fixes:
            if f.get("rule_id") == r.get("rule_id") and f.get("station") in ("", "*", r.get("station")) and f.get("lc") in ("", "*", str(r.get("lc"))):
                r["auto_fix"] = str(f.get("id"))
                if int(hashlib.md5(r["key"].encode()).hexdigest(), 16) % 10 == 0: r["sample_check"] = "yes"
                break
    return rows

def merge_exceptions(old, new_rows, done_ids, now_txt):
    """Keep every decision. Old flags of re-processed files that no longer appear are kept as 'withdrawn', never deleted.
    A decision follows its call by the call's start time, so it stays with the right call when calls are renumbered
    (e.g. two halves of one call joined into one)."""
    def sec(t):
        try: m, s_ = str(t).split(":")[-2:]; return int(m) * 60 + int(s_)
        except Exception: return None
    def close(o, n):
        a, b = sec(o.get("call_start")), sec(n.get("call_start"))
        return a is None or b is None or abs(a - b) <= 3
    by_key = {r["key"]: r for r in old}
    by_rule = {}
    for r in old:
        if r.get("file_id") in done_ids: by_rule.setdefault((r.get("file_id"), r.get("rule_id")), []).append(r)
    rows = [r for r in old if r.get("file_id") not in done_ids]
    used = set(); out_new = []
    for r in new_rows:
        o = by_key.get(r["key"])
        if o is not None and not close(o, r): o = None
        if o is None:
            o = next((c for c in by_rule.get((r.get("file_id"), r.get("rule_id")), []) if c["key"] not in used and sec(c.get("call_start")) is not None
                      and sec(r.get("call_start")) is not None and abs(sec(c.get("call_start")) - sec(r.get("call_start"))) <= 3), None)
        r = dict(r)
        if o is not None:
            used.add(o["key"]); r.update({k: o.get(k, "") for k in REVIEW_COLS if o.get(k, "") and k not in ("auto_fix", "sample_check")})
        out_new.append(r)
    new_keys = {r["key"] for r in out_new}
    for r in old:
        if r.get("file_id") in done_ids and r["key"] not in used:
            r = dict(r); r["status"] = "withdrawn"; r["withdrawn_at"] = r.get("withdrawn_at") or now_txt
            if r["key"] in new_keys: r["key"] += "|old " + now_txt   # its key now belongs to a different call: kept as history under its own key
            rows.append(r)
    rows += out_new
    if SOP_TABLE:   # new SOP saved: every item still waiting for review from before its effective date is withdrawn (decision 19-11-2026)
        eff = SOP_TABLE[-1]["effective_from"]
        for r in rows:
            if str(r.get("date") or "") < eff and r.get("status") != "withdrawn" and (not r.get("decision") or r.get("decision") == "listen"):
                r["status"] = "withdrawn"; r["withdrawn_at"] = r.get("withdrawn_at") or (now_txt + " (new SOP)")
    return rows

def upload_rows(listing, index, floor):
    from identify import identify, folder_day_from
    import coverage
    out = []
    for x in listing:
        r = ident_x(x)
        if not r["date"] or f'{r["date"]:%Y-%m}' < floor: continue
        up = datetime.datetime.fromisoformat(x["createdTime"].replace("Z", "+00:00")).astimezone(IST) if x.get("createdTime") else None
        cut = coverage.cutoff_for(r["date"])
        out.append({"drive_id": x["id"], "recording_date": str(r["date"]), "station": r["station"] or "",
                    "gates": "" if r["ambiguous"] else ", ".join(r["gates"] or []), "name": x["name"],
                    "uploaded_at": f"{up:%Y-%m-%d %H:%M}" if up else "", "cutoff": f"{cut:%Y-%m-%d %H:%M}",
                    "on_time": "" if not up else ("yes" if up.replace(second=0, microsecond=0) <= cut else "no"),
                    "file_id": index.get(x["id"], {}).get("file_id", "")})
    return sorted(out, key=lambda r: (r["recording_date"], r["station"], r["name"]), reverse=True)

def unmatched_rows(listing, index, now):
    """Files uploaded in the last 45 days whose date or gate could not be read from the name / folder (not hidden: flagged for a manual check)."""
    since = now - datetime.timedelta(days=45); out = []
    for x in listing:
        try: up = datetime.datetime.fromisoformat(x["createdTime"].replace("Z", "+00:00")).astimezone(IST) if x.get("createdTime") else None
        except ValueError: up = None
        if up and up < since: continue
        r = ident_x(x); prob = []
        if not r.get("date"): prob.append("date not found")
        if not r.get("station"): prob.append("station not found")
        elif not r.get("gates"): prob.append("gate not found")
        if prob:
            out.append({"drive_id": x["id"], "file_id": index.get(x["id"], {}).get("file_id", ""), "name": x["name"], "folder": x["rel"],
                        "uploaded_at": f"{up:%Y-%m-%d %H:%M}" if up else "", "date": str(r.get("date") or ""), "station": r.get("station") or "",
                        "gates": ", ".join(r.get("gates") or []), "problem": ", ".join(prob)})
    return sorted(out, key=lambda r: r["uploaded_at"], reverse=True)

def clip_start(name, day):
    """Recording start time from the S&T file name (e.g. TKP000_20261230_050722_..., MGAE261230001952, ... 261226002202.wav); None if absent."""
    name = str(name or ""); day = str(day or "")
    for m in re.finditer(r"(?<!\d)(20\d{6})[_\-\s]?(\d{6})(?!\d)|(?<!\d)(\d{6})(\d{6})(?!\d)", name):
        ymd = m.group(1) or ("20" + m.group(3)); hms = m.group(2) or m.group(4)
        try:
            dt = datetime.datetime.strptime(ymd + hms, "%Y%m%d%H%M%S")
        except ValueError:
            continue
        if not day or dt.strftime("%Y-%m-%d") == day: return dt
    return None

def _offset(t):
    try:
        p = [int(x) for x in str(t).split(":")]
        return p[0] * 60 + p[1] if len(p) == 2 else p[0] * 3600 + p[1] * 60 + p[2]
    except Exception:
        return None

def _spoken_hm(s):
    m = re.search(r"(\d{1,2})[:.](\d{2})", str(s or ""))
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m and int(m.group(1)) < 24 and int(m.group(2)) < 60 else ""

def pn_rows(d):
    """One row per call with what the gate register needs (SR 16.03 [iii], ER correction slip 27 of 22.12.2026): clock time, train, line, PNs, LV."""
    name = d.get("drive_name") or pathlib.Path(d.get("src", "")).name
    t0 = clip_start(name, d.get("date")); out = []
    gates = [g for g in (d.get("gates") or []) if g]
    for c in d.get("calls", []):
        x = c.get("extracted") or {}; v = c.get("verified") or {}; off = _offset(c.get("start"))
        if t0 and off is not None: tm, src = (t0 + datetime.timedelta(seconds=off)).strftime("%H:%M"), "file name"
        else:
            tm = _spoken_hm(x.get("time_SM") if c.get("type") == "advice" else x.get("time_GM")) or _spoken_hm(x.get("time_SM") or x.get("time_GM"))
            src = "spoken" if tm else ""
        num = lambda k: re.sub(r"\D", "", str(x.get(k) or "").translate(DIGIT_MAP)).lstrip("0")
        lv = ""
        if c.get("type") == "opening":
            f = next((f for f in c.get("findings", []) if f.get("rule_id") == "T6"), None)
            lv = "" if not f else ("Yes" if f["status"] == "ok" else "No" if f["status"] in ("breach", "observation") else "?")
        dirn = str(x.get("direction_SM") or x.get("line_SM") or x.get("direction_GM") or x.get("line_GM") or "").upper()
        dirn = "UP" if dirn.startswith("UP") else "DN" if dirn.startswith(("DN", "DOWN")) else dirn
        out.append({"file_id": d["file_id"], "call_id": c["call_id"], "date": d.get("date"), "station": d.get("station"),
                    "lc": c.get("gate_mentioned") or (gates[0] if len(gates) == 1 else ", ".join(gates)), "recording": name,
                    "seq": (t0.strftime("%H%M%S") if t0 else "") + f"-{off if off is not None else 0:05d}", "time": tm, "time_src": src,
                    "type": c.get("type") or "other", "train": v.get("sm_train_no") or v.get("gm_train_no") or "", "dir": dirn,
                    "sm_pn": num("pn_SM_given"), "gm_pn": num("pn_GM_given"), "lv": lv})
    return out

def call_rows(d, checked=""):
    return [{"file_id": d["file_id"], "call_id": c["call_id"], "date": d.get("date"), "station": d.get("station"),
             "lc": ", ".join(d.get("gates") or []) or c.get("gate_mentioned") or "", "gate_spoken": c.get("gate_mentioned") or "", "recording": d.get("drive_name") or pathlib.Path(d["src"]).name,
             "type": c.get("type"), "start": c.get("start"), "end": c.get("end"), "verdict": c.get("verdict"),
             "train": (c.get("verified") or {}).get("sm_train_no") or "", "summary": c.get("summary"),
             "utterances": json.dumps([dict({k: u.get(k) for k in ("t", "speaker", "text", "en")}, **({"ai": u.get("speaker_ai")} if u.get("speaker_ai") and u.get("speaker_ai") != u.get("speaker") else {})) for u in c.get("utterances", [])], ensure_ascii=False),
             "type_ai": c.get("type_ai") if c.get("type_ai") and c.get("type_ai") != c.get("type") else "", "corrected_by": c.get("corrected_by", ""), "checked_at": checked,
             "checklist": checklist(c)}
            for c in d.get("calls", [])]

def file_row(d, meta):
    s = d.get("summary", {})
    return {"file_id": d["file_id"], "date": d.get("date"), "station": d.get("station"), "gates": ", ".join(d.get("gates") or []),
            "recording": d.get("drive_name"), "drive_id": d.get("drive_id"), "uploaded_at": meta.get("createdTime", ""), "duration_s": d.get("duration"),
            "calls": s.get("calls"), "pass": s.get("pass"), "fail": s.get("fail"), "needs_listening": s.get("needs_listening"), "breaches": s.get("breaches"),
            "quality": d.get("quality"), "model": d.get("model"), "status": "done", "error": "", "processed_at": d.get("processed_at"), "audio_flag": audio_flag(d),
            "audio_guess": audio_guess(d), "listen_v": d.get("listen_v", 1), "sop_version": d.get("sop_version", 1)}

def to_mp3(wav, out):
    subprocess.run([FFMPEG, "-v", "fatal", "-y", "-i", str(wav), "-ac", "1", "-ar", "16000", "-b:a", "32k", str(out)], check=True)

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--dates"); ap.add_argument("--reevaluate", action="store_true"); ap.add_argument("--coverage-only", action="store_true"); ap.add_argument("--files", default="", help="comma list of file_ids (reevaluate only these)")
    ap.add_argument("--force", action="store_true", help="re-transcribe clips of --dates even if already done")
    ap.add_argument("--recut", action="store_true", help="long clips of --dates heard again with overlapping windows; saved speech-to-text is reused (Gemini only)")
    a = ap.parse_args()
    if a.recut: a.force = True
    now = datetime.datetime.now(IST); I = gstore.ids(); sid = gstore.spreadsheet_id()
    gstore.ensure_tabs(sid, ["Exceptions", "Calls", "Files", "Upload position", "Gate x day", "Meta", "Uploads", "Gates", "Learned", "Corrections", "Unmatched", "SOP", "PNCalls"])
    corr = gstore.read_tab(sid, "Corrections")
    global SOP_TABLE, ASSIGN
    SOP_TABLE = load_sop(gstore.read_tab(sid, "SOP")); ASSIGN = load_assign(corr)
    if SOP_TABLE: log(f"new SOP in force from {SOP_TABLE[-1]['effective_from']}")
    if a.force and not a.dates: sys.exit("--force needs --dates")
    old_files = gstore.read_tab(sid, "Files")
    old_meta = {r.get("key"): r.get("value") for r in gstore.read_tab(sid, "Meta")}
    ai = {"ai_status": old_meta.get("ai_status", "ok"), "ai_message": old_meta.get("ai_message", ""), "ai_limit_at": old_meta.get("ai_limit_at", "")}
    recheck = {r["drive_id"] for r in old_files if r.get("audio_decision") == "ok_recheck" and r.get("drive_id")}
    mode = "reevaluate" if a.reevaluate else ("coverage" if a.coverage_only else ("full" if a.force else "normal"))
    prog = {"mode": mode, "started": f"{now:%d-%m-%Y %H:%M}", "step": 1, "steps": 3, "stage": "Looking for clips in Drive", "done": 0, "total": 0, "current": "", "state": "running"}
    gstore.set_progress(sid, prog)
    log(f"Run at {now:%d-%m-%Y %H:%M} IST. Data folder id {I['root']}, sheet id {sid}")

    # 1. list the source Drive folder (names + Google's upload time)
    listing = []
    for f, rel in walk(gstore.drive(), source_folder_id()):
        if pathlib.Path(f["name"]).suffix.lower() in AUDIO_EXT:
            listing.append({"id": f["id"], "name": f["name"], "rel": rel, "createdTime": f.get("createdTime"), "modifiedTime": f.get("modifiedTime"), "size": f.get("size")})
    gstore.put_json(I["state"], "drive_listing.json", listing); (DATA / "drive_listing.json").write_text(json.dumps(listing), encoding="utf-8")
    log(f"{len(listing)} audio files on Drive")
    index = gstore.get_json(I["state"], "index.json", {})       # drive_id -> {file_id, status, date, name, error}
    log(f"{sum(1 for v in index.values() if v.get('status') == 'done')} recordings already processed")
    processed = []                                              # docs processed / re-evaluated this run

    # 2. choose and process clips
    if not a.coverage_only and not a.reevaluate:
        want = parse_dates(a.dates)
        if want is None:
            back = int(SETTINGS.get("cloud_backlog_days", 7)); y = now.date()
            want = {y - datetime.timedelta(days=i) for i in range(back + 1)}
        floor = str(SETTINGS.get("process_from", "2000-01"))
        todo = []
        retry_from = now.date() - datetime.timedelta(days=int(SETTINGS.get("retry_failed_days", 7)))
        def _lv(r):
            try: return float(r.get("listen_v") or 1)
            except Exception: return 1.0
        heard_v3 = {r.get("drive_id") for r in old_files if _lv(r) >= (3.1 if a.recut else 3)}   # already listened to with the current instructions
        if a.recut:   # only clips long enough to have been cut into windows
            from pipeline import WINDOW
            short = {r.get("drive_id") for r in old_files if float(r.get("duration_s") or 0) <= WINDOW + 20}
            heard_v3 |= short
        for x in listing:
            dt = ident_x(x)["date"]; st0 = index.get(x["id"], {}).get("status")
            if a.force and st0 == "done" and x["id"] in heard_v3: continue     # a re-listen run that was cut short goes on where it stopped
            if x["id"] in recheck or (dt in want and f"{dt:%Y-%m}" >= floor and (a.force or st0 != "done")):
                todo.append((dt, x))
            elif x["id"] in ASSIGN and dt and st0 != "done":   # a reviewer gave the missing date / gate: process it now
                todo.append((dt, x))
            elif not a.dates and st0 in ("error", "waiting") and dt and dt >= retry_from:   # failed earlier: retry, after the new days
                todo.append((dt, x))
        # today's and yesterday's clips first (needed for tonight's review), then older failed clips oldest-first
        todo.sort(key=lambda t: (0 if t[0] in want else 1, t[0] or now.date(), t[1]["name"]))
        log(f"{len(todo)} clip(s) to process for {len(want)} day(s)")
        ai = {"ai_status": "ok", "ai_message": "", "ai_limit_at": ""}
        existing_audio = gstore.list_names(I["audio"])
        prog.update(step=2, stage="Listening to clips", total=len(todo)); gstore.set_progress(sid, prog)
        tmp = pathlib.Path(tempfile.mkdtemp())
        from pipeline import process
        from identify import folder_day_from
        import time as _time
        t_budget = _time.time() + 60 * float(SETTINGS.get("run_listen_minutes", 90))   # GitHub stops a run at 120 min; leave time to update the register
        import threading
        from concurrent.futures import ThreadPoolExecutor
        lock = threading.Lock(); put_lock = threading.Lock(); stop = {"why": ""}; started = [0]; aiw = {}
        workers = max(1, int(SETTINGS.get("parallel_clips", 3)))     # clips listened to at the same time (each mostly waits on Sarvam / Gemini)

        def one(item):
            i, (dt, x) = item
            with lock:
                if stop["why"]: return
                if _time.time() > t_budget:
                    if not stop["why"]: stop["why"] = "budget"; print(f"time budget reached; clips not yet started wait for the next run", flush=True)
                    return
                started[0] += 1
                prog.update(done=len(processed), current=x["name"]); gstore.set_progress(sid, prog)
            local = tmp / f"{i}_{safe_name(x['name'])}"
            try:
                local.write_bytes(gstore.get_bytes(x["id"], supports_all=True))
                ofid = index.get(x["id"], {}).get("file_id")
                if a.recut and ofid:   # bring the saved transcript so its speech-to-text is reused
                    od = gstore.get_json(I["calls"], f"{ofid}.json", None)
                    if od: (DATA / "calls" / f"{ofid}.json").write_text(json.dumps(od, ensure_ascii=False), encoding="utf-8")
                fid, st = process(local, folder_day_from(tuple(p for p in x["rel"].strip("/").split("/") if p)), drive_id=x["id"], name=x["name"],
                                  force=a.force or x["id"] in recheck, reuse_stt=a.recut)
                if st in ("done", "skip") and (DATA / "calls" / f"{fid}.json").exists():
                    d = json.loads((DATA / "calls" / f"{fid}.json").read_text(encoding="utf-8")); d["drive_name"] = x["name"]; d["uploaded_at"] = x.get("createdTime")
                    assign_doc(d, x)
                    gstore.put_json(I["calls"], f"{fid}.json", d)
                    if f"{fid}.mp3" not in existing_audio or x["id"] in recheck or a.force:
                        mp3 = tmp / f"{fid}.mp3"; to_mp3(DATA / "wav" / f"{fid}.wav", mp3); gstore.put_file(I["audio"], f"{fid}.mp3", mp3, "audio/mpeg")
                    with lock:
                        index[x["id"]] = {"file_id": fid, "status": "done", "date": str(dt), "name": x["name"]}; processed.append((d, x))
                        first = len(processed) == 1
                    if first and old_meta.get("ai_status") in ("stt_credit", "limit"):   # services work again: clear the old red banner now, not at the end
                        try:
                            m = dict(old_meta, ai_status="ok", ai_message="", ai_limit_at="")
                            gstore.write_tab(sid, "Meta", ["key", "value"], [{"key": k, "value": v} for k, v in m.items()])
                        except Exception as e: log(f"  (could not clear the AI banner: {e})")
                    log(f"  [{i}/{len(todo)}] done   {x['name']}  calls={d['summary']['calls']} breaches={d['summary']['breaches']}")
                else:
                    with lock: index[x["id"]] = {"status": "error", "date": str(dt), "name": x["name"], "error": st[:300]}
                    log(f"  [{i}/{len(todo)}] {st[:80]}  {x['name']}")
                    if "SpeechCreditExhausted" in st or "Payment Required" in st:
                        with lock:
                            index[x["id"]] = {"status": "waiting", "date": str(dt), "name": x["name"], "error": "Speech credit exhausted"}
                            if not stop["why"]:
                                stop["why"] = "stt"
                                aiw.update(ai_status="stt_credit", ai_limit_at=f"{now:%d-%m-%Y %H:%M}",
                                           ai_message=f"Speech-to-text service (Sarvam) refused the {now:%H:%M} run: its credit is exhausted (or the key is invalid). "
                                                      f"{len(todo) - len(processed)} clip(s) could not be transcribed. Recharge the Sarvam account; the next run then picks up every waiting clip of the last 7 days.")
                                log("  Sarvam credit exhausted - stopping; remaining clips wait for the next run")
                    if "daily free quota" in st or "QuotaExhausted" in st:
                        with lock:
                            index[x["id"]] = {"status": "waiting", "date": str(dt), "name": x["name"], "error": "AI daily limit"}
                            if not stop["why"]:
                                stop["why"] = "quota"
                                aiw.update(ai_status="limit", ai_limit_at=f"{now:%d-%m-%Y %H:%M}",
                                           ai_message=f"AI daily limit reached during the {now:%H:%M} run: {len(todo) - len(processed)} clip(s) could not be processed. "
                                                      "The free limit resets around 13:30 IST; the next run after that picks them up (or add Gemini credit).")
                                log("  Gemini quota exhausted - remaining clips will be picked up next run")
            except Exception as e:
                with lock: index[x["id"]] = {"status": "error", "date": str(dt), "name": x["name"], "error": str(e)[:300]}
                log(f"  [{i}] ERROR {x['name']}: {e}")
            finally:
                local.unlink(missing_ok=True)
            with put_lock:
                with lock: snap = dict(index)
                gstore.put_json(I["state"], "index.json", snap)   # after every clip, so a stopped run never repeats finished clips

        log(f"listening with {workers} clip(s) at a time")
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(one, enumerate(todo, 1)))
        if aiw: ai = aiw
        if stop["why"] == "budget":
            print(f"time budget reached after {started[0]} clip(s); the remaining {len(todo) - started[0]} wait for the next run", flush=True)
            if a.force: pathlib.Path("continue.txt").write_text(a.dates or ""); pathlib.Path("continue_mode.txt").write_text("recut" if a.recut else "full")   # re-listen of a date range: the workflow starts the next part itself
        prog.update(done=len(processed), current=""); gstore.set_progress(sid, prog)
        # clips finished by an earlier run that was stopped before it updated the register
        in_sheet = {r.get("file_id") for r in old_files}; here = {d["file_id"] for d, _ in processed}
        cfiles = None; by_drive = {x["id"]: x for x in listing}
        for did, v in index.items():
            if v.get("status") == "done" and v.get("file_id") and v["file_id"] not in in_sheet and v["file_id"] not in here:
                cfiles = cfiles or gstore.list_names(I["calls"]); meta = cfiles.get(f'{v["file_id"]}.json')
                if meta:
                    d = json.loads(gstore.get_bytes(meta["id"]).decode("utf-8")); processed.append((d, by_drive.get(did, {})))
                    log(f"  recovered from an earlier stopped run: {v.get('name')}")

    # 3. re-evaluate everything against current rules (free)
    only = {f.strip() for f in a.files.split(",") if f.strip()}
    if a.reevaluate or (only and not a.coverage_only):   # all stored calls, or just the recordings with reviewer corrections
        files = gstore.list_names(I["calls"]); by_drive = {x["id"]: x for x in listing}
        have = {d["file_id"] for d, _ in processed}
        if only: files = {n: m for n, m in files.items() if n.rsplit(".", 1)[0] in only and n.rsplit(".", 1)[0] not in have}
        prog.update(step=2, stage="Re-applying the rules", total=len(files)); gstore.set_progress(sid, prog)
        for k, (n, meta) in enumerate(files.items(), 1):
            d = json.loads(gstore.get_bytes(meta["id"]).decode("utf-8"))
            x0 = by_drive.get(d.get("drive_id"))
            if x0:   # re-read station / gate / date from the file name with the current alias tables and the reviewer's assignment (free)
                idn = ident_x(x0)
                if idn.get("station"): d["station"] = idn["station"]; d["gates"] = idn["gates"] or d.get("gates")
                if idn.get("date"): d["date"] = str(idn["date"])
            apply_corrections(d, corr)
            d = evaluate(d)
            gstore.put_bytes(I["calls"], n, json.dumps(d, ensure_ascii=False, indent=1).encode("utf-8"), "application/json", existing_id=meta["id"])
            processed.append((d, by_drive.get(d.get("drive_id"), {})))
            if k % 10 == 0: log(f"  re-evaluated {k}/{len(files)}"); prog.update(done=k); gstore.set_progress(sid, prog)
        log(f"re-evaluated {len(processed)} recordings")

    # 4. update the Sheet (keep review decisions)
    if processed:
        if not a.reevaluate:   # newly processed clips: reviewer corrections and assignments, then the SOP in force on the recording day
            for d, x in processed:
                assign_doc(d, x); apply_corrections(d, corr); evaluate(d)
        done_ids = {d["file_id"] for d, _ in processed}
        new_rows = [r for d, _ in processed for r in exception_rows(d)]
        prog.update(step=3, stage="Updating the register and reports", current=""); gstore.set_progress(sid, prog)
        gstore.set_busy(sid, True)
        try:
            rows = merge_exceptions(gstore.read_tab(sid, "Exceptions"), new_rows, done_ids, f"{now:%d-%m-%Y %H:%M}")
            fixes = [f for f in gstore.read_tab(sid, "Learned") if f.get("status") == "approved"]
            apply_fixes(rows, fixes)
            rows.sort(key=lambda r: (r.get("date") or "", r.get("station") or "", r.get("file_id"), r.get("call_id"), r.get("rule_id")), reverse=True)
            gstore.write_tab(sid, "Exceptions", EXC_HDR, rows)
            calls = [r for r in gstore.read_tab(sid, "Calls") if r.get("file_id") not in done_ids]
            for d, _ in processed: calls += call_rows(d, f"{now:%Y-%m-%d %H:%M:%S}")
            gstore.write_tab(sid, "Calls", CALL_HDR, sorted(calls, key=lambda r: (r.get("date") or "", r["file_id"], r["call_id"]), reverse=True))
            # PN record for the register check (from the date set in settings: SOP 3 / ER correction slip 27)
            pn_from = str(SETTINGS.get("pn_register_from", "2026-12-26"))
            pns = [r for r in gstore.read_tab(sid, "PNCalls") if r.get("file_id") not in done_ids]
            for d, _ in processed:
                if str(d.get("date") or "") >= pn_from: pns += pn_rows(d)
            gstore.write_tab(sid, "PNCalls", PN_HDR, sorted(pns, key=lambda r: (r.get("date") or "", r.get("lc") or "", r.get("seq") or "")))
            old_files = gstore.read_tab(sid, "Files"); aud = {r.get("drive_id"): r for r in old_files}
            frows = [r for r in old_files if r.get("file_id") not in done_ids]
            for d, meta in processed:
                fr = file_row(d, meta); prev = aud.get(d.get("drive_id")) or {}
                for k in AUDIO_COLS: fr[k] = prev.get(k, "")
                if fr["audio_decision"] == "ok_recheck" and d.get("drive_id") in recheck and not a.reevaluate: fr["audio_decision"] = "rechecked"
                frows.append(fr)
            gstore.write_tab(sid, "Files", FILE_HDR, sorted(frows, key=lambda r: (r.get("date") or "", r.get("station") or ""), reverse=True))
        finally:
            gstore.set_busy(sid, False)
        log(f"sheet: {len(rows)} exception rows, {len(calls)} calls, {len(frows)} files")
        excel_register(sid, I)

    # 5. upload position (coverage) for the months touched: current month and previous month
    import coverage
    months = {(now.year, now.month)}
    prev = now.replace(day=1) - datetime.timedelta(days=1)
    if f"{prev:%Y-%m}" >= str(SETTINGS.get("process_from", "2000-01")): months.add((prev.year, prev.month))
    up_rows, mx_rows = [], []
    for y, m in sorted(months):
        last = now.day if (y, m) == (now.year, now.month) else 31
        out = HERE / "reports" / f"upload_coverage_{y}-{m:02d}.xlsx"
        coverage.main(DATA / "drive_listing.json", out, y, m, last)
        gstore.put_file(I["reports"], out.name, out, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        snaps = sorted((HERE / "reports" / "snapshots").glob(f"{out.stem}_as_on_*.xlsx"))
        if snaps: gstore.put_file(I["reports"], snaps[-1].name, snaps[-1], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        import openpyxl
        wb = openpyxl.load_workbook(out)
        ws = wb["Daily summary"]; hdr = [c.value for c in ws[5]]
        for r in ws.iter_rows(min_row=6, values_only=True):
            if r[0]: up_rows.append(dict(zip(hdr, r)))
        if (y, m) == (now.year, now.month):
            wm = wb["Gate x day"]; mh = [str(c.value) for c in wm[3]]
            for r in wm.iter_rows(min_row=4, values_only=True): mx_rows.append(dict(zip(mh, r)))
            mx_hdr = mh
    up_rows.sort(key=lambda r: datetime.datetime.strptime(r["Date"], "%d-%m-%Y"), reverse=True)
    gstore.write_tab(sid, "Upload position", list(up_rows[0].keys()) if up_rows else ["Date"], up_rows)
    if mx_rows: gstore.write_tab(sid, "Gate x day", mx_hdr, mx_rows)

    # 5b. upload list (per clip, for the daily letter) and the gate list
    gstore.write_tab(sid, "Uploads", UPLOAD_HDR, upload_rows(listing, index, str(SETTINGS.get("process_from", "2000-01"))))
    gstore.write_tab(sid, "Unmatched", UNMATCHED_HDR, unmatched_rows(listing, index, now))
    from identify import GATES
    gstore.write_tab(sid, "Gates", GATE_HDR, [{k: g.get(k, "") for k in GATE_HDR} for g in GATES if (g.get("active") or "yes").lower() != "no"])

    # 5c. rolling storage: our mp3 copies of clips with nothing flagged are removed after audio_keep_days (the original stays in the S&T folder);
    #     a clip with any breach / item to listen / decision keeps its audio as evidence. Transcripts (calls/*.json) and the register are never removed.
    store = {}
    try:
        keep_days = int(SETTINGS.get("audio_keep_days", 120))
        if mode == "normal" and keep_days > 0:
            cut = str(now.date() - datetime.timedelta(days=keep_days))
            flagged = {r.get("file_id") for r in gstore.read_tab(sid, "Exceptions") if r.get("status") in ("breach", "needs_listening") or r.get("decision")}
            dated = {r.get("file_id"): str(r.get("date") or "") for r in gstore.read_tab(sid, "Files")}
            removed = 0
            for name, meta_ in gstore.list_names(I["audio"]).items():
                fid = name.rsplit(".", 1)[0]; d = dated.get(fid, "")
                if d and d < cut and fid not in flagged:
                    try: gstore.delete(meta_["id"]); removed += 1
                    except Exception as e: log(f"  could not remove old audio {name}: {e}")
            if removed: log(f"rolling storage: removed {removed} mp3 copies of clean clips older than {keep_days} days")
            store["audio_removed_last"] = removed
        used, limit = gstore.storage()
        store.update(drive_used_gb=round(used / 1e9, 2), drive_limit_gb=round(limit / 1e9, 2) if limit else "", drive_used_pct=round(100 * used / limit) if limit else "")
        log(f"Drive storage: {store['drive_used_gb']} GB of {store['drive_limit_gb']} GB")
    except Exception as e:
        log(f"storage check skipped: {e}")

    # 6. meta for the web page
    errs = sum(1 for v in index.values() if v.get("status") == "error")
    meta = [{"key": "last_run", "value": f"{now:%d-%m-%Y %H:%M} IST"}, {"key": "cutoff_rule", "value": coverage.RULE_TEXT},
            {"key": "cutoff_time", "value": coverage.CUT_HM}, {"key": "cutoff_days_after", "value": coverage.CUT_DAYS},
            {"key": "audio_folder_id", "value": I["audio"]}, {"key": "data_folder_id", "value": I["root"]}, {"key": "reports_folder_id", "value": I["reports"]},
            *[{"key": k, "value": v} for k, v in store.items()],
            {"key": "processed_total", "value": sum(1 for v in index.values() if v.get("status") == "done")}, {"key": "errors_total", "value": errs},
            {"key": "processed_this_run", "value": len(processed)}]
    floor_day = (now - datetime.timedelta(days=int(SETTINGS.get("cloud_backlog_days", 1)))).date()
    retry_day = (now - datetime.timedelta(days=int(SETTINGS.get("retry_failed_days", 7)))).date()
    wl = [ident_x(x)["date"] or floor_day for x in listing
          if index.get(x["id"], {}).get("status") != "done" and ((ident_x(x)["date"] or floor_day) >= floor_day
             or (index.get(x["id"], {}).get("status") in ("error", "waiting") and (ident_x(x)["date"] or floor_day) >= retry_day))]
    waiting = len(wl); meta.append({"key": "clips_waiting_oldest", "value": f"{min(wl):%d-%m-%Y}" if wl else ""})
    meta += [{"key": k, "value": v} for k, v in ai.items()] + [{"key": "clips_waiting", "value": waiting}]
    gstore.write_tab(sid, "Meta", ["key", "value"], meta)
    n_items = sum(len(exception_rows(d)) for d, _ in processed) if mode in ("normal", "full") else 0
    end = datetime.datetime.now(IST)
    prog.update(failed=sum(1 for v in index.values() if v.get("status") in ("error", "waiting") and v.get("date", "") >= f"{now.date() - datetime.timedelta(days=7)}"),
                ai_status=ai.get("ai_status", "ok"))
    prog.update(state="stopped_limit" if ai.get("ai_status") in ("limit", "stt_credit") and mode == "normal" else "finished", finished=f"{end:%d-%m-%Y %H:%M}",
                stage="Finished", step=3, current="", processed=len(processed), new_items=n_items, message=ai.get("ai_message", "") if mode == "normal" else "")
    gstore.set_progress(sid, prog)
    log("finished")

def excel_register(sid, I):
    import openpyxl
    from openpyxl.styles import Font
    rows = gstore.read_tab(sid, "Exceptions")
    for name, flt in [("exception_register.xlsx", lambda r: True), ("exception_register_confirmed.xlsx", lambda r: r.get("decision") == "confirmed")]:
        wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Exceptions"; ws.append(EXC_HDR[1:])
        for c in ws[1]: c.font = Font(bold=True)
        for r in rows:
            if flt(r): ws.append([r.get(h) for h in EXC_HDR[1:]])
        p = HERE / "reports" / name; p.parent.mkdir(parents=True, exist_ok=True); wb.save(p)
        gstore.put_file(I["reports"], name, p, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

if __name__ == "__main__":
    try: main()
    except Exception:
        traceback.print_exc(); sys.exit(1)
