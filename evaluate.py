"""Deterministic SOP evaluation on top of the diarized transcript.
The LLM supplies utterances (speaker, text) and candidate 'extracted' fields; here every field is verified against
what that speaker actually said, and rules.yaml decides the findings. Editable, explainable, no hallucinated passes."""
import re
from common import RULES

DIGIT_MAP = str.maketrans("०१२३४५६७८९০১২৩৪৫৬৭৮৯", "01234567890123456789")
NUM_WORDS = {  # spoken digits -> digit (hi / bn / en), used when the transcript spelled numbers out
 "zero":"0","one":"1","two":"2","three":"3","four":"4","five":"5","six":"6","seven":"7","eight":"8","nine":"9",
 "शून्य":"0","एक":"1","दो":"2","तीन":"3","चार":"4","पांच":"5","पाँच":"5","छह":"6","छः":"6","सात":"7","आठ":"8","नौ":"9",
 "শূন্য":"0","এক":"1","দুই":"2","তিন":"3","চার":"4","পাঁচ":"5","ছয়":"6","সাত":"7","আট":"8","নয়":"9",
 "double":"2x","डबल":"2x","ডাবল":"2x","triple":"3x"}
DIR_WORDS = {"UP": ["up", "अप", "आप", "আপ", "আপে", "ऊपर"], "DOWN": ["down", "dn", "डाउन", "डॉन", "ডাউন", "ডাউনে", "নিচে"]}
LINE_WORDS = ["line", "लाइन", "लाईन", "লাইন", "rev", "reverse", "रिवर्स", "রিভার্স", "single", "सिंगल", "mainline", "main line", "मेन लाइन", "মেন লাইন", "loop", "लूप", "লুপ"]
CLOSED_WORDS = ["gate closed", "gate close", "band", "bandh", "बंद", "बन्द", "বন্ধ", "closed", "क्लोज", "ক্লোজ"]
OPEN_WORDS = ["open", "khol", "खोल", "খোল", "खुल", "খুল", "ओपन", "ওপেন"]
PN_WORDS = ["private", "प्राइवेट", "প্রাইভেট", "pn", "number", "नंबर", "नम्बर", "নম্বর", "নাম্বার", "confirmation", "कन्फर्मेशन", "কনফার্মেশন", "information", "इन्फॉर्मेशन", "ইনফরমেশন", "ka", "का", "কা", "er", "এর"]

def digits_in(text):
    """All digit strings spoken in an utterance (handles 'double 2' -> '22')."""
    t = text.translate(DIGIT_MAP).lower()
    toks = re.findall(r"\d+|[a-zऀ-ॿঀ-৿]+", t)
    out = []; i = 0
    while i < len(toks):
        tok = toks[i]
        if tok in NUM_WORDS and NUM_WORDS[tok].endswith("x") and i + 1 < len(toks):
            nxt = toks[i+1]; d = nxt if nxt.isdigit() else NUM_WORDS.get(nxt, "")
            if d and not d.endswith("x"): out.append(d * int(NUM_WORDS[tok][0])); i += 2; continue
        if tok.isdigit(): out.append(tok)
        elif tok in NUM_WORDS and not NUM_WORDS[tok].endswith("x"): out.append(NUM_WORDS[tok])
        i += 1
    # also merge consecutive single digits spoken one by one: 3 5 0 1 6 -> 35016
    merged = []; run = ""
    for d in out:
        if len(d) == 1: run += d
        else:
            if run: merged.append(run); run = ""
            merged.append(d)
    if run: merged.append(run)
    return out + merged

def spk_text(call, spk):
    return " ".join(u.get("text", "") + " " + u.get("en", "") for u in call.get("utterances", []) if u.get("speaker") == spk)

def has_number(call, spk, num):
    if not num: return False
    num = str(num).translate(DIGIT_MAP); num = re.sub(r"\D", "", num)
    if not num: return False
    joined = "".join(digits_in(spk_text(call, spk)))
    return any(num == d or (len(num) >= 4 and num in d) for d in digits_in(spk_text(call, spk))) or (len(num) >= 4 and num in joined)

def has_words(call, spk, words):
    t = spk_text(call, spk).lower()
    return any(w in t for w in words)

def has_direction(call, spk, direction):
    if not direction: return False
    return has_words(call, spk, DIR_WORDS.get(str(direction).upper(), [str(direction).lower()]))

def name_tokens(name):
    return [w for w in re.findall(r"[a-zऀ-ॿঀ-৿]{3,}", str(name).lower()) if w not in ("local", "express", "passenger", "train")]

def has_name(call, spk, name):
    if not name: return False
    t = spk_text(call, spk).lower()
    toks = name_tokens(name)
    if not toks:  # 'goods'/'local' only
        return any(w in t for w in ["goods", "malgadi", "मालगाड़ी", "मालगाडी", "মালগাড়ি", "local", "लोकल", "লোকাল", "express", "एक्सप्रेस", "এক্সপ্রেস", "passenger", "पैसेंजर", "প্যাসেঞ্জার", "memu", "मेमू", "emu"])
    return any(tok in t for tok in toks) or any(w in t for w in ["मालगाड़ी", "মালগাড়ি", "malgadi", "goods"]) and "goods" in str(name).lower()

def pn_numbers(call, exclude):
    """Short numbers (1-4 digits) spoken by SM and by GM, excluding train numbers, clock times and gate numbers."""
    def nums(spk):
        txt = re.sub(r"\b\d{1,2}[:.]\d{2}\b", " ", spk_text(call, spk))
        return {d.lstrip("0") or "0" for d in digits_in(txt) if 1 <= len(d) <= 4 and d not in exclude}
    return nums("SM"), nums("GM")

def verify(call):
    """Return dict of verified facts for the call (True/False/None=unknown), with evidence."""
    x = call.get("extracted") or {}
    v = {}
    v["sm_train_no"]  = x.get("train_number_SM") if has_number(call, "SM", x.get("train_number_SM")) else None
    v["gm_train_no"]  = x.get("train_number_GM") if has_number(call, "GM", x.get("train_number_GM")) else None
    if not v["gm_train_no"] and v["sm_train_no"] and has_number(call, "GM", v["sm_train_no"]): v["gm_train_no"] = v["sm_train_no"]
    v["sm_name"]      = bool(x.get("train_name_SM")) and has_name(call, "SM", x.get("train_name_SM"))
    v["gm_name"]      = bool(x.get("train_name_SM") or x.get("train_name_GM")) and has_name(call, "GM", x.get("train_name_GM") or x.get("train_name_SM"))
    v["sm_dir"]       = has_direction(call, "SM", x.get("direction_SM")) or has_words(call, "SM", DIR_WORDS["UP"] + DIR_WORDS["DOWN"])
    v["gm_dir"]       = has_direction(call, "GM", x.get("direction_GM") or x.get("direction_SM")) or has_words(call, "GM", DIR_WORDS["UP"] + DIR_WORDS["DOWN"])
    v["sm_line"]      = has_words(call, "SM", LINE_WORDS)
    v["gm_line"]      = has_words(call, "GM", LINE_WORDS)
    v["gm_closed"]    = has_words(call, "GM", CLOSED_WORDS)
    v["sm_closed_ack"]= has_words(call, "SM", CLOSED_WORDS)
    excl = {str(n) for n in (x.get("train_number_SM"), x.get("train_number_GM"), x.get("gate_identified"), call.get("gate_mentioned")) if n and str(n) not in (call.get("pn_fix_src") or [])}
    excl |= {e[-3:] for e in excl if len(e) == 5} | {e[-2:] for e in excl if len(e) == 5}
    sm_n, gm_n = pn_numbers(call, excl); both = sorted(sm_n & gm_n, key=int)
    v["pn_both"] = both
    v["pn_sm"] = x.get("pn_SM_given"); v["pn_gm"] = x.get("pn_GM_given")
    v["time"]         = bool(x.get("time_stated")) or bool(re.search(r"\b\d{1,2}[:.]\d{2}\b|time|टाइम|টাইম|baje|बजे|টা", spk_text(call, "SM") + spk_text(call, "GM"), re.I))
    v["gate_ident"]   = bool(x.get("gate_identified")) or bool(re.search(r"gate|गेट|গেট|number|नंबर|নম্বর", (call.get("utterances") or [{}])[0].get("text", "") if call.get("utterances") else "", re.I))
    v["n_utt"]        = len(call.get("utterances") or [])
    return v

def pn_note(v):
    b = v["pn_both"]
    if len(b) >= 2: return f"PNs {', '.join(b)} spoken by both parties"
    if len(b) == 1: return f"only PN {b[0]} repeated back; the other party's PN not repeated"
    return "no private number repeated back by both parties"

def ts(call, spk=None, contains=None):
    for u in call.get("utterances") or []:
        if (spk is None or u.get("speaker") == spk) and (contains is None or any(c in (u.get("text","")+u.get("en","")).lower() for c in contains)):
            return u.get("t")
    return call.get("start")

def quote(call, spk):
    us = [u for u in call.get("utterances") or [] if u.get("speaker") == spk]
    return " / ".join(u.get("text", "") for u in us)[:200]

# ---------------- SOP version 2 ----------------
SOP2_DEFAULT = {"version": 2, "items": {"sm_train_number": "required", "sm_line": "required", "sm_time": "required",
                                        "gm_train_number": "required", "gm_line": "required", "gm_time": "required",
                                        "pn_information": "required", "pn_confirmation": "required", "pn_other": "required"},
                "goods_exempt": True}
GOODS_WORDS = ["goods", "malgadi", "maal gadi", "मालगाड़ी", "मालगाडी", "माल गाड़ी", "মালগাড়ি", "মাল গাড়ি", "boxn", "bcn", "bobr", "bcna", "btpn", "brn",
               "light engine", "लाइट इंजन", "লাইট ইঞ্জিন", "tower car", "tower wagon", "टावर", "টাওয়ার", "departmental", "special", "स्पेशल", "স্পেশাল", "empty rake", "rake"]
HOUR_WORDS = r"(?:baje|बजे|বাজে|টা|o'?clock|ghanta|घंटा|hrs|hours)"
HOUR_NUMS = ["das", "dus", "gyarah", "barah", "ek", "do", "teen", "char", "paanch", "panch", "chhe", "che", "saat", "aath", "nau", "दस", "ग्यारह", "बारह",
             "দশ", "এগারো", "বারো", "ten", "eleven", "twelve"]
NUMW = "|".join(sorted({re.escape(w) for w, d in NUM_WORDS.items() if not d.endswith("x")} | {re.escape(w) for w in HOUR_NUMS}, key=len, reverse=True))

def clock_time(text):
    """True only for a clear clock time: 10:42 / 10.42, '10 baje', 'আটটা', 'time 8 26', 'ten forty two o'clock'. A bare '42' is not a time."""
    t = text.translate(DIGIT_MAP).lower()
    if re.search(r"(?<![\d])([01]?\d|2[0-3])[:.][0-5]\d(?![\d])", t): return True
    if re.search(r"(\d{1,2}|" + NUMW + r")\s*-?\s*" + HOUR_WORDS, t): return True
    if re.search(r"(time|टाइम|টাইম|समय|সময়)\W{0,3}(\d{1,2})\W{1,3}(\d{2})(?!\d)", t): return True
    if re.search(r"(time|टाइम|টাইম|समय|সময়)\W{0,3}\d{3,4}(?!\d)", t): return True   # 'time 826'
    return False

def is_goods(call):
    k = str((call.get("extracted") or {}).get("train_kind") or "").lower()
    if call.get("train_kind_override"): return call["train_kind_override"] == "goods"
    if k in ("goods", "light_engine", "departmental", "special", "non_scheduled"): return True
    t = (spk_text(call, "SM") + " " + spk_text(call, "GM")).lower()
    return any(w in t for w in GOODS_WORDS)

def pn_exact(call, v):
    """(ok, note): both private numbers spoken by both sides; a number repeated with different digits is a wrong repeat."""
    x = call.get("extracted") or {}
    excl = {str(n) for n in (x.get("train_number_SM"), x.get("train_number_GM"), x.get("gate_identified"), call.get("gate_mentioned")) if n and str(n) not in (call.get("pn_fix_src") or [])}
    excl |= {e[-3:] for e in excl if len(e) == 5} | {e[-2:] for e in excl if len(e) == 5}
    sm_n, gm_n = pn_numbers(call, excl)
    wrong = []
    for given_by, said, other in (("SM", x.get("pn_SM_given"), gm_n), ("Gateman", x.get("pn_GM_given"), sm_n)):
        g = re.sub(r"\D", "", str(said or "").translate(DIGIT_MAP)).lstrip("0")
        if g and g not in other:
            near = [o for o in other if o != g and len(o) == len(g) and sorted(o) == sorted(g)]
            if near: wrong.append(f"{given_by}'s PN {g} repeated as {near[0]}")
    for given_by, key in (("SM", "pn_SM_repeated_as"), ("Gateman", "pn_GM_repeated_as")):
        rep = re.sub(r"\D", "", str(x.get(key) or "").translate(DIGIT_MAP)).lstrip("0")
        g = re.sub(r"\D", "", str(x.get("pn_" + ("SM" if given_by == "SM" else "GM") + "_given") or "").translate(DIGIT_MAP)).lstrip("0")
        if rep and g and rep != g and not any(g in w for w in wrong): wrong.append(f"{given_by}'s PN {g} repeated as {rep}")
    both = v["pn_both"]
    if wrong: return False, "private number repeated wrongly: " + "; ".join(wrong)
    if len(both) >= 2: return True, f"PNs {', '.join(both)} given and repeated by both"
    if len(both) == 1: return False, f"only PN {both[0]} repeated back; the other party's PN not repeated"
    return False, "no private number given and repeated back by both parties"

def evaluate_v2(doc, sop):
    """New SOP (version 2). sop = {"items": {...: required|noted|off}, "goods_exempt": bool}."""
    rules = {r["id"]: r for r in RULES["rules"] if r.get("enabled", True)}
    st = dict(SOP2_DEFAULT["items"]); st.update((sop or {}).get("items") or {})
    exempt = (sop or {}).get("goods_exempt", True)
    thr = RULES.get("scoring", {}).get("confidence_threshold", 0.6)
    calls = doc.get("calls") or []
    llm = {c["call_id"]: {f["rule_id"]: f for f in (c.get("llm_findings") or c.get("findings") or []) if isinstance(f, dict) and f.get("rule_id")} for c in calls}
    for c in calls:
        c["pn_fix"], c["pn_fix_src"], c["pn_unsure"] = {}, [], {}   # older SOP: judged as before
        v = verify(c); typ = c.get("type") or "other"; out = []
        for pre in ("sm", "gm"):
            if str(v.get(f"{pre}_train_no") or "") in c["pn_fix_src"]: v[f"{pre}_train_no"] = ""   # a private number heard as a train number
        v["sm_time"] = clock_time(spk_text(c, "SM")); v["gm_time"] = clock_time(spk_text(c, "GM"))
        v["sm_line2"] = bool(v["sm_dir"] or v["sm_line"]); v["gm_line2"] = bool(v["gm_dir"] or v["gm_line"])
        for pre, spk in (("sm", "SM"), ("gm", "GM")):   # a 5-digit train number heard in that speaker's own words counts even if the AI did not extract it
            if not v[f"{pre}_train_no"]:
                five = [d for d in digits_in(spk_text(c, spk)) if len(d) == 5 and d not in c["pn_fix_src"]]
                if five: v[f"{pre}_train_no"] = five[0]
        v["goods"] = is_goods(c); v["sop"] = 2
        ok_pn, pn_txt = pn_exact(c, v); v["pn_ok"] = ok_pn; v["pn_note"] = pn_txt
        c["verified"] = v
        def add(rid, ok, conf, t, q, note, sev):
            if rid not in rules or sev == "off": return
            status = "needs_listening" if ok is None else ("ok" if ok else ("needs_listening" if conf < thr else sev))
            out.append({"rule_id": rid, "status": status, "severity": sev, "confidence": conf, "t": t or c.get("start"), "quote": q, "note": note})
        def details(rid, who, spk, pre):
            items = [("train number", bool(v[f"{pre}_train_no"]) or (exempt and v["goods"]), st[f"{pre}_train_number"]),
                     ("line", v[f"{pre}_line2"], st[f"{pre}_line"]), ("time", v[f"{pre}_time"], st[f"{pre}_time"])]
            items = [i for i in items if i[2] != "off"]
            if not items: return
            req_miss = [n for n, ok, s in items if not ok and s == "required"]; noted_miss = [n for n, ok, s in items if not ok and s == "noted"]
            goods = " (goods / non-scheduled train: number not required)" if v["goods"] and exempt and not v[f"{pre}_train_no"] else ""
            if req_miss: add(rid, False, 0.9 if v["n_utt"] > 1 else 0.5, ts(c, spk), quote(c, spk), f"{who} did not state: " + ", ".join(req_miss + noted_miss) + goods, "breach")
            elif noted_miss: add(rid, False, 0.9, ts(c, spk), quote(c, spk), f"{who} did not state: " + ", ".join(noted_miss) + " (noted, not counted)" + goods, "observation")
            else: add(rid, True, 0.9, ts(c, spk), "", "train number, line and time given" + goods, "breach")
        def pn(rid, key):
            s = st[key]
            add(rid, ok_pn, 0.85 if v["n_utt"] > 1 else 0.5, ts(c, None, PN_WORDS), "", pn_txt, "breach" if s == "required" else ("observation" if s == "noted" else "off"))
        if typ == "advice":
            details("S1", "SM", "SM", "sm"); pn("S2", "pn_information")
        elif typ == "closure":
            details("S3", "Gateman", "GM", "gm"); pn("S4", "pn_confirmation")
        else:
            pn("S5", "pn_other")
        if typ in ("advice", "closure") and "G1" in rules:
            add("G1", v["gate_ident"], 0.7, c.get("start"), "", "gate/station identified" if v["gate_ident"] else "no gate/station identification at start", rules["G1"]["severity"])
        for rid in ("G3", "G4"):
            f = llm.get(c["call_id"], {}).get(rid)
            if f and rid in rules: add(rid, f.get("status") == "ok", float(f.get("confidence", 0.6)), f.get("t"), f.get("quote", ""), f.get("note", ""), rules[rid]["severity"])
        c["llm_findings"] = c.get("llm_findings") or c.get("findings"); c["findings"] = out
        sev = {f["status"] for f in out}
        c["verdict"] = "fail" if "breach" in sev else "needs_listening" if "needs_listening" in sev else ("pass" if out else "not_applicable")
    if doc.get("quality") == "truncated":
        for c in calls:
            if c["verdict"] in ("pass", "fail"): c["verdict"] = "needs_listening"
    doc["sop_version"] = 2
    doc["summary"] = {"calls": len(calls), "pass": sum(c["verdict"] == "pass" for c in calls), "fail": sum(c["verdict"] == "fail" for c in calls),
                      "needs_listening": sum(c["verdict"] == "needs_listening" for c in calls),
                      "breaches": sum(1 for c in calls for f in c["findings"] if f["status"] == "breach")}
    return doc

# ---------------- SOP version 3: Railway Board letter 2026/TT-IV/12/7 dated 10.11.2026 (Sr DOM/HWH 16.12.2026); in force from 26-12-2026 ----------------
SOP3_DEFAULT = {"version": 3, "goods_exempt": True, "items": {
    # closing - information call (SM -> gateman)
    "sm_train_number": "required", "sm_line": "required", "sm_time": "noted", "sm_pn": "required", "pn_repeat_information": "noted",
    # closing - confirmation call (gateman -> SM)
    "gm_gate_closed": "required", "gm_pn": "required", "gm_train_number": "noted", "gm_line": "noted", "gm_time": "noted", "pn_repeat_confirmation": "noted",
    # opening (gateman asks, SM authorises)
    "gm_trains_passed": "required", "opening_pns": "required", "pn_repeat_opening": "noted",
    # any other call
    "pn_other": "required", "pn_repeat_other": "noted",
    # sequence: gate reported closed twice with no opening permission call between (normally-open gates only)
    "opened_without_permission": "required"}}
PASSED_WORDS = ["tail lamp", "tail board", "taillamp", "last vehicle", "lv", "टेल", "टेल लैंप", "লাস্ট", "টেল", "টেল ল্যাম্প", "pass", "पास", "পাস", "चला गया", "चले गए",
                "निकल गया", "निकल गई", "निकल गए", "गुजर", "চলে গেছে", "চলে গেল", "বেরিয়ে", "পার হয়ে", "clear", "क्लियर", "ক্লিয়ার", "complete", "कम्प्लीट", "কমপ্লিট"]
OPEN_ROAD = None

def _open_gates():
    """LC numbers whose normal position is 'Open To Road Traffic' (gates.csv)."""
    global OPEN_ROAD
    if OPEN_ROAD is None:
        import csv, pathlib
        try:
            rows = csv.DictReader(open(pathlib.Path(__file__).parent / "config" / "gates.csv", encoding="utf-8"))
            OPEN_ROAD = {r["lc_no"] for r in rows if "open" in str(r.get("position", "")).lower()}
        except Exception:
            OPEN_ROAD = set()
    return OPEN_ROAD

PN_PHRASES = ["private", "प्राइवेट", "প্রাইভেট", "প্রাইভেটে", "confirmation", "कन्फर्मेशन", "कंफर्मेशन", "কনফার্মেশন", "কনফার্ম", "information", "इन्फॉर्मेशन",
              "इनफार्मेशन", "ইনফরমেশন", "ইনফর্মেশন", "open number", "ओपन नंबर", "ओपन नम्बर", "ওপেন নম্বর", "ওপেন নাম্বার", "power number", "पावर नंबर",
              "नंबर लीजिए", "नंबर लिजिए", "नंबर दीजिए", "नंबर लो", "নম্বর নিন", "নাম্বার নিন", "pn ", "p.n"]

def pn_tail_fix(call):
    """Safety net for private numbers joined with other words by the speech-to-text (decision 01-01-2027).
    A 4-6 digit number heard right after private-number words is taken as the private number the other side says back
    when the reply repeats its last 2-3 digits (21459 -> 59), or when it is a 2-3 digit number said twice (8585 -> 85).
    If the reply does not match at all, the number is marked unsure so the item goes to a reviewer instead of a breach.
    Sets call['pn_fix'] = {spk: pn}, call['pn_fix_src'] = {heard numbers}, call['pn_unsure'] = {spk: heard}. The transcript is not changed."""
    fix, src, unsure = {}, set(), {}
    U = call.get("utterances") or []
    for i, u in enumerate(U):
        spk = u.get("speaker")
        if spk not in ("SM", "GM") or spk in fix: continue
        t = (u.get("text") or "").translate(DIGIT_MAP); tl = t.lower()
        pos = min([tl.find(w) for w in PN_PHRASES if w in tl] or [-1])
        if pos < 0: continue
        for m in re.finditer(r"\d{4,6}", t[pos:]):
            x = m.group(0); pn = None
            replies = [w for w in U[i + 1:i + 4] if w.get("speaker") not in (spk, None)]
            said = [d for w in replies for d in digits_in(w.get("text", ""))]
            for y in said:
                if 2 <= len(y) <= 3 and x.endswith(y): pn = y; break
            if pn is None and len(x) in (4, 6) and x[:len(x) // 2] == x[len(x) // 2:]:
                pn = x[:len(x) // 2]
            if pn is not None:
                fix[spk] = pn; src.add(x); break
            if len(x) <= 5 and not any(d == x for d in said):
                unsure.setdefault(spk, x)
    call["pn_fix"] = fix; call["pn_fix_src"] = sorted(src); call["pn_unsure"] = {k: v for k, v in unsure.items() if k not in fix}
    return fix

def _pn_sets(call):
    x = call.get("extracted") or {}
    excl = {str(n) for n in (x.get("train_number_SM"), x.get("train_number_GM"), x.get("gate_identified"), call.get("gate_mentioned")) if n and str(n) not in (call.get("pn_fix_src") or [])}
    excl |= {e[-3:] for e in excl if len(e) == 5} | {e[-2:] for e in excl if len(e) == 5}
    return pn_numbers(call, excl)

def _num(s):
    return re.sub(r"\D", "", str(s or "").translate(DIGIT_MAP)).lstrip("0")

def pn_given(call, spk):
    """(ok, confidence, number): the speaker gave a private number in this call."""
    x = call.get("extracted") or {}; key = "pn_SM_given" if spk == "SM" else "pn_GM_given"
    g = _num(x.get(key)); sm_n, gm_n = _pn_sets(call); own = sm_n if spk == "SM" else gm_n
    n_utt = len(call.get("utterances") or [])
    f = (call.get("pn_fix") or {}).get(spk)
    if f and (not g or g == f or g in (call.get("pn_fix_src") or [])): return True, 0.85, f
    if g and (g in own or has_number(call, spk, g)): return True, 0.9, g
    u = (call.get("pn_unsure") or {}).get(spk)
    if u and not g: return None, 0.5, u   # a long number after private-number words that the reply does not match: listen
    if own and has_words(call, spk, PN_WORDS): return True, 0.7, sorted(own, key=int)[0]
    if g: return None, 0.5, g          # the AI heard a number but it is not in that speaker's own words: listen
    return False, (0.85 if n_utt > 1 else 0.5), ""

def pn_repeat(call):
    """(ok, note): every private number given is said back by the other party, with the same digits."""
    x = call.get("extracted") or {}; sm_n, gm_n = _pn_sets(call); probs = []; given = []
    for who, spk, key, rep_key, other in (("SM", "SM", "pn_SM_given", "pn_SM_repeated_as", gm_n), ("Gateman", "GM", "pn_GM_given", "pn_GM_repeated_as", sm_n)):
        g = _num(x.get(key)); f = (call.get("pn_fix") or {}).get(spk)
        if f and (not g or g == f or g in (call.get("pn_fix_src") or [])):
            given.append(f)
            if f not in other: probs.append(f"{who}'s PN {f} not said back")
            continue
        if not g or not has_number(call, spk, g): continue     # only a number that speaker really said
        given.append(g); rep = _num(x.get(rep_key))
        if rep and rep != g: probs.append(f"{who}'s PN {g} said back as {rep}")
        elif g not in other: probs.append(f"{who}'s PN {g} not said back")
    if probs: return False, "; ".join(probs)
    if given: return True, "PN " + ", ".join(given) + " said back"
    return False, "no private number to say back"

def trains_passed(call):
    """(ok, confidence, quote): gateman says all trains have passed completely (tail lamp / last vehicle seen) before asking to open."""
    x = call.get("extracted") or {}; ai = x.get("trains_passed_confirmed_by_GM"); q = str(x.get("trains_passed_quote") or "").strip()
    gm = spk_text(call, "GM").lower(); kw = any(w in gm for w in PASSED_WORDS)
    found = bool(q) and q.lower()[:25] in gm
    if ai is True and (found or kw): return True, 0.9, q
    if ai is True: return None, 0.5, q
    if ai is False and not kw: return False, 0.85, ""
    if ai is None and "trains_passed_confirmed_by_GM" not in x:   # recording listened to before this item existed
        return (True, 0.7, "") if kw else (None, 0.5, "")
    return (True, 0.65, "") if kw else (False, 0.75, "")

def evaluate_v3(doc, sop):
    """SOP version 3. sop = {"items": {...: required|noted|off}, "goods_exempt": bool}."""
    rules = {r["id"]: r for r in RULES["rules"] if r.get("enabled", True)}
    st = dict(SOP3_DEFAULT["items"]); st.update((sop or {}).get("items") or {})
    exempt = (sop or {}).get("goods_exempt", True)
    thr = RULES.get("scoring", {}).get("confidence_threshold", 0.6)
    calls = doc.get("calls") or []
    llm = {c["call_id"]: {f["rule_id"]: f for f in (c.get("llm_findings") or c.get("findings") or []) if isinstance(f, dict) and f.get("rule_id")} for c in calls}
    for c in calls:
        pn_tail_fix(c)
        v = verify(c); typ = c.get("type") or "other"; out = []
        for pre in ("sm", "gm"):
            if str(v.get(f"{pre}_train_no") or "") in c["pn_fix_src"]: v[f"{pre}_train_no"] = ""   # a private number heard as a train number
        v["sm_time"] = clock_time(spk_text(c, "SM")); v["gm_time"] = clock_time(spk_text(c, "GM"))
        v["sm_line2"] = bool(v["sm_dir"] or v["sm_line"]); v["gm_line2"] = bool(v["gm_dir"] or v["gm_line"])
        for pre, spk in (("sm", "SM"), ("gm", "GM")):
            if not v[f"{pre}_train_no"]:
                five = [d for d in digits_in(spk_text(c, spk)) if len(d) == 5 and d not in c["pn_fix_src"]]
                if five: v[f"{pre}_train_no"] = five[0]
        v["goods"] = is_goods(c); v["sop"] = 3
        rep_ok, rep_note = pn_repeat(c); v["pn_repeat_ok"] = rep_ok; v["pn_repeat_note"] = rep_note
        _pg = lambda spk, k: (c["pn_fix"].get(spk) if c["pn_fix"].get(spk) and (_num((c.get("extracted") or {}).get(k)) in ("", c["pn_fix"].get(spk)) or _num((c.get("extracted") or {}).get(k)) in c["pn_fix_src"]) else _num((c.get("extracted") or {}).get(k)))
        v["pn_both"] = sorted({n for n in (_pg("SM", "pn_SM_given"), _pg("GM", "pn_GM_given")) if n}, key=int) or v["pn_both"]
        c["verified"] = v
        def add(rid, ok, conf, t, q, note, setting):
            if rid not in rules or setting == "off": return
            sev = "breach" if setting == "required" else "observation"
            status = "needs_listening" if ok is None else ("ok" if ok else ("needs_listening" if conf < thr else sev))
            out.append({"rule_id": rid, "status": status, "severity": sev, "confidence": conf, "t": t or c.get("start"), "quote": q, "note": note})
        def details(rid, who, spk, pre, keys):
            items = [("train number", bool(v[f"{pre}_train_no"]) or (exempt and v["goods"]), st[keys[0]]),
                     ("line", v[f"{pre}_line2"], st[keys[1]]), ("time", v[f"{pre}_time"], st[keys[2]])]
            goods = " (goods / non-scheduled train: number not required)" if v["goods"] and exempt and not v[f"{pre}_train_no"] else ""
            req = [i for i in items if i[2] == "required"]; nt = [i for i in items if i[2] == "noted"]
            conf = 0.9 if v["n_utt"] > 1 else 0.5
            if req:
                miss = [n for n, ok, s in req if not ok]
                add(rid, not miss, conf, ts(c, spk), quote(c, spk), (f"{who} did not state: " + ", ".join(miss)) if miss else ", ".join(n for n, _, _ in req) + " given" + goods, "required")
            if nt:
                miss = [n for n, ok, s in nt if not ok]
                add("T10", not miss, 0.9, ts(c, spk), quote(c, spk), (f"{who} did not state: " + ", ".join(miss) + " (noted, not counted)") if miss else ", ".join(n for n, _, _ in nt) + " given" + goods, "noted")
        def given(rid, spk, who, key):
            ok, conf, n = pn_given(c, spk)
            add(rid, ok, conf, ts(c, spk, PN_WORDS), "", f"{who} gave private number {n}" if ok else (f"{who}'s private number {n} not clearly heard - listen" if ok is None else f"{who} did not give a private number"), st[key])
        def repeat(key):
            add("T3", rep_ok, 0.85 if v["n_utt"] > 1 else 0.5, ts(c, None, PN_WORDS), "", rep_note + ("" if rep_ok else " (noted, not counted)" if st[key] == "noted" else ""), st[key])
        if typ == "advice":
            details("T1", "SM", "SM", "sm", ("sm_train_number", "sm_line", "sm_time"))
            given("T2", "SM", "SM", "sm_pn"); repeat("pn_repeat_information")
        elif typ == "closure":
            add("T4", v["gm_closed"], 0.9 if v["n_utt"] > 1 else 0.5, ts(c, "GM", CLOSED_WORDS), quote(c, "GM"),
                "gateman reported the gate closed" if v["gm_closed"] else "gateman did not say the gate is closed", st["gm_gate_closed"])
            given("T5", "GM", "Gateman", "gm_pn"); repeat("pn_repeat_confirmation")
            details("T10", "Gateman", "GM", "gm", ("gm_train_number", "gm_line", "gm_time"))
        elif typ == "opening":
            ok, conf, q = trains_passed(c)
            add("T6", ok, conf, ts(c, "GM", PASSED_WORDS), q or quote(c, "GM"),
                "gateman confirmed all trains passed completely" if ok else ("not clear whether the gateman confirmed all trains passed - listen" if ok is None
                else "gateman asked to open without confirming that all trains passed completely (tail lamp / last vehicle)"), st["gm_trains_passed"])
            g1, c1, n1 = pn_given(c, "GM"); g2, c2, n2 = pn_given(c, "SM")
            okb = None if None in (g1, g2) else (g1 and g2)
            miss = [w for w, g in (("gateman (asking to open)", g1), ("SM (authorising)", g2)) if g is False]
            add("T7", okb, min(c1, c2), ts(c, None, PN_WORDS), "", ("private numbers given by both: " + ", ".join(n for n in (n1, n2) if n)) if okb else
                ("private number not given by: " + ", ".join(miss) if miss else "private numbers not clearly heard - listen"), st["opening_pns"])
            repeat("pn_repeat_opening")
        else:
            g1, c1, n1 = pn_given(c, "GM"); g2, c2, n2 = pn_given(c, "SM")
            okb = None if None in (g1, g2) else (g1 and g2)
            miss = [w for w, g in (("gateman", g1), ("SM", g2)) if g is False]
            add("T8", okb, min(c1, c2), ts(c, None, PN_WORDS), "", "private numbers given by both" if okb else ("private number not given by: " + ", ".join(miss) if miss else "private numbers not clearly heard - listen"), st["pn_other"])
            repeat("pn_repeat_other")
        if typ in ("advice", "closure") and "G1" in rules:
            add("G1", v["gate_ident"], 0.7, c.get("start"), "", "gate/station identified" if v["gate_ident"] else "no gate/station identification at start", "noted" if rules["G1"]["severity"] != "breach" else "required")
        for rid in ("G3", "G4"):
            f = llm.get(c["call_id"], {}).get(rid)
            if f and rid in rules: add(rid, f.get("status") == "ok", float(f.get("confidence", 0.6)), f.get("t"), f.get("quote", ""), f.get("note", ""), "noted" if rules[rid]["severity"] != "breach" else "required")
        c["llm_findings"] = c.get("llm_findings") or c.get("findings"); c["findings"] = out
    # T9: a normally-open gate reported closed twice with no opening permission call between -> it was opened without permission (reviewer confirms)
    gates = [g for g in (doc.get("gates") or []) if g]
    if st["opened_without_permission"] != "off" and "T9" in rules:
        def tsec_(t):
            try: m, s_ = str(t).split(":"); return int(m) * 60 + int(s_)
            except Exception: return 0
        def gate_of(c):
            g = str(c.get("gate_mentioned") or "").strip()
            return g if g else (gates[0] if len(gates) == 1 else "")
        open_road = _open_gates()
        seq = {}
        for c in sorted(calls, key=lambda k: tsec_(k.get("start"))):
            g = gate_of(c)
            if g and (g in open_road or any(g == o.split("/")[0] or o.startswith(g + "/") for o in open_road)) and c.get("type") in ("closure", "opening"):
                seq.setdefault(g, []).append(c)
        for g, cs in seq.items():
            for a_, b_ in zip(cs, cs[1:]):
                if a_.get("type") == "closure" and b_.get("type") == "closure":
                    sev = "breach" if st["opened_without_permission"] == "required" else "observation"
                    b_["findings"].append({"rule_id": "T9", "status": sev, "severity": sev, "confidence": 0.6, "t": b_.get("start"), "quote": "",
                                           "note": f"LC {g}: gate reported closed at {a_.get('start')} and again at {b_.get('start')} with no opening permission call between - check whether the gate was opened without permission"})
    for c in calls:
        sev = {f["status"] for f in c["findings"]}
        c["verdict"] = "fail" if "breach" in sev else "needs_listening" if "needs_listening" in sev else ("pass" if c["findings"] else "not_applicable")
    if doc.get("quality") == "truncated":
        for c in calls:
            if c["verdict"] in ("pass", "fail"): c["verdict"] = "needs_listening"
    doc["sop_version"] = 3
    doc["summary"] = {"calls": len(calls), "pass": sum(c["verdict"] == "pass" for c in calls), "fail": sum(c["verdict"] == "fail" for c in calls),
                      "needs_listening": sum(c["verdict"] == "needs_listening" for c in calls),
                      "breaches": sum(1 for c in calls for f in c["findings"] if f["status"] == "breach")}
    return doc

def evaluate_file(doc, sop=None):
    """Adds verified facts and deterministic findings to each call of a processed file dict. Returns doc.
    sop: None = the old SOP (rules.yaml A/C rules); a dict with version 2 = the new SOP (S rules)."""
    if sop and int(sop.get("version", 1)) == 3: return evaluate_v3(doc, sop)
    if sop and int(sop.get("version", 1)) == 2: return evaluate_v2(doc, sop)
    doc["sop_version"] = 1
    rules = {r["id"]: r for r in RULES["rules"] if r.get("enabled", True)}
    chk = RULES.get("item_checks", {}); keep = lambda items: [(k, o) for k, o in items if chk.get(k.replace(" ", "_"), True) is True]
    name_obs = chk.get("train_name") == "observation"
    thr = RULES.get("scoring", {}).get("confidence_threshold", 0.6)
    calls = doc.get("calls") or []
    llm = {c["call_id"]: {f["rule_id"]: f for f in (c.get("llm_findings") or c.get("findings") or []) if isinstance(f, dict) and f.get("rule_id")} for c in calls}
    advice_ids = [c["call_id"] for c in calls if c.get("type") == "advice"]
    closure_links = {c.get("extracted", {}).get("linked_advice_call") for c in calls if c.get("type") == "closure"}
    for c in calls:
        v = verify(c); c["verified"] = v; out = []
        typ = c.get("type") or "other"
        def add(rid, ok, conf=1.0, t=None, q="", note=""):
            r = rules.get(rid)
            if not r: return
            if ok is None: st = "needs_listening"
            elif ok: st = "ok"
            else: st = "needs_listening" if conf < thr else r["severity"]
            out.append({"rule_id": rid, "status": st, "severity": r["severity"], "confidence": conf, "t": t or c.get("start"), "quote": q, "note": note})
        missing = lambda items: ", ".join(k for k, ok in items if not ok)
        if typ == "advice":
            sm_items = keep([("train number", bool(v["sm_train_no"])), ("train name", v["sm_name"]), ("direction", v["sm_dir"]), ("line", v["sm_line"])])
            add("A1", all(o for _, o in sm_items), 0.9, ts(c, "SM"), quote(c, "SM"), "SM did not state: " + missing(sm_items) if not all(o for _, o in sm_items) else "all required items stated")
            gm_items = keep([("train number", bool(v["gm_train_no"]) and (not v["sm_train_no"] or v["gm_train_no"] == v["sm_train_no"])), ("train name", v["gm_name"]), ("direction", v["gm_dir"]), ("line", v["gm_line"])])
            note = ("GM did not repeat: " + missing(gm_items)) if not all(o for _, o in gm_items) else "repeated all required items"
            if v["sm_train_no"] and v["gm_train_no"] and v["gm_train_no"] != v["sm_train_no"]: note = f"train number mismatch SM {v['sm_train_no']} vs GM {v['gm_train_no']}"
            add("A2", all(o for _, o in gm_items), 0.9 if v["n_utt"] > 1 else 0.5, ts(c, "GM"), quote(c, "GM"), note)
            if name_obs:
                miss = [w for w, ok in (("SM", v["sm_name"]), ("Gateman", v["gm_name"])) if not ok]
                add("N1", not miss, 0.9, ts(c, "SM"), "", ("train name not said by: " + ", ".join(miss)) if miss else "train name said by both")
            add("A3", len(v["pn_both"]) >= 2, 0.85, ts(c, None, PN_WORDS), "", pn_note(v))
        elif typ == "closure":
            gm_items = [("gate closed", v["gm_closed"])] + keep([("train number", bool(v["gm_train_no"])), ("train name", v["gm_name"]), ("direction", v["gm_dir"]), ("line", v["gm_line"])])
            add("C1", all(o for _, o in gm_items), 0.9, ts(c, "GM"), quote(c, "GM"), ("GM closure call missing: " + missing(gm_items)) if not all(o for _, o in gm_items) else "complete closure message")
            sm_items = [("gate closed", v["sm_closed_ack"]), ("train number", bool(v["sm_train_no"]))]
            add("C2", all(o for _, o in sm_items), 0.8, ts(c, "SM"), quote(c, "SM"), ("SM did not acknowledge verbatim: " + missing(sm_items)) if not all(o for _, o in sm_items) else "acknowledged")
            if name_obs:
                add("N1", bool(v["gm_name"]), 0.9, ts(c, "GM"), "", "train name said by Gateman" if v["gm_name"] else "train name not said by Gateman")
            add("C3", len(v["pn_both"]) >= 2, 0.85, ts(c, None, PN_WORDS), "", pn_note(v))
        elif typ == "opening":
            add("O1", True, 1.0, c.get("start"), "", "gate opening communicated")
        if typ in ("advice", "closure"):
            add("G1", v["gate_ident"], 0.7, c.get("start"), "", "gate/station identified" if v["gate_ident"] else "no gate/station identification at start")
            add("G2", v["time"], 0.7, ts(c, None, ["time", "टाइम", "টাইম"]), "", "time stated" if v["time"] else "time not stated")
            for rid in ("G3", "G4"):   # discipline / clarity: taken from the LLM's judgement, downgraded to observation
                f = llm.get(c["call_id"], {}).get(rid)
                if f: add(rid, f.get("status") == "ok", float(f.get("confidence", 0.6)), f.get("t"), f.get("quote", ""), f.get("note", ""))
        c["llm_findings"] = c.get("llm_findings") or c.get("findings"); c["findings"] = out
        sev = {f["status"] for f in out}
        c["verdict"] = ("not_applicable" if typ in ("other", "opening") else "fail" if "breach" in sev else "needs_listening" if "needs_listening" in sev else "pass")
    # C4: every advice call should have a closure call in the file
    for c in calls:
        if c.get("type") == "advice" and "C4" in rules:
            linked = c["call_id"] in closure_links or any(k.get("type") == "closure" for k in calls)
            c["findings"].append({"rule_id": "C4", "status": "ok" if linked else "observation", "severity": rules["C4"]["severity"], "confidence": 0.6,
                                  "t": c.get("end"), "quote": "", "note": "closure call found in file" if linked else "no closure call found in this file (may be in another recording)"})
    # G5: several gates in one file -> each gate must get a full advice message
    gates_adv = [c.get("gate_mentioned") for c in calls if c.get("type") == "advice"]
    if len(set(g for g in gates_adv if g)) > 1 and "G5" in rules:
        for c in calls:
            if c.get("type") == "advice":
                full = c["verified"]["sm_train_no"] and c["verified"]["sm_dir"]
                c["findings"].append({"rule_id": "G5", "status": "ok" if full else rules["G5"]["severity"], "severity": rules["G5"]["severity"], "confidence": 0.8,
                                      "t": c.get("start"), "quote": "", "note": f"gate {c.get('gate_mentioned')}: " + ("full message" if full else "only PN/partial message")})
                if not full and c["verdict"] == "pass": c["verdict"] = "fail"
    if doc.get("quality") == "truncated":
        for c in calls:
            if c["verdict"] in ("pass", "fail"): c["verdict"] = "needs_listening"
    doc["summary"] = {"calls": len(calls), "pass": sum(c["verdict"] == "pass" for c in calls), "fail": sum(c["verdict"] == "fail" for c in calls),
                      "needs_listening": sum(c["verdict"] == "needs_listening" for c in calls),
                      "breaches": sum(1 for c in calls for f in c["findings"] if f["status"] == "breach")}
    return doc

if __name__ == "__main__":
    import sys, json, glob, pathlib
    for f in sys.argv[1:] or glob.glob("data/calls/*.json"):
        p = pathlib.Path(f); d = json.loads(p.read_text(encoding="utf-8")); d = evaluate_file(d)
        p.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8"); print(p.name, d["summary"])
