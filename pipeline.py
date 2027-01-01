"""Process voice-logger files: identify -> wav -> Sarvam -> Gemini diarize -> Gemini SOP evaluation -> data/calls/<id>.json
Usage: python pipeline.py <file-or-folder> [more ...]   (re-run is safe; processed files are skipped)"""
import sys, json, pathlib, datetime, traceback, threading
IDX_LOCK = threading.Lock()   # clips are processed in parallel; the local index is read-modify-written under this lock
from common import *
from identify import identify, folder_day_from
from evaluate import evaluate_file
from textmode import analyse_text

CONTEXT = ("Indian Railways voice-logger / phone recording, Howrah division (Eastern Railway). Speakers: a Station Master (SM) "
           "and one or more Level-Crossing Gatemen (GM). Languages: Hindi, Bengali, English, code-mixed. Typical content: "
           "train number (5 digits), train name/type, direction UP/DOWN, line (UP/DN/REV/SL), 'gate band / গেট বন্ধ' (gate closed), "
           "private numbers (PN, 2-3 digit numbers given and repeated), clock time, and for gate opening: the gateman saying the train(s) passed completely "
           "(tail lamp / last vehicle seen) and asking permission to open, the SM authorising with a private number. Numbers may be spoken digit by digit in Hindi, Bengali or English. "
           "PRIVATE NUMBERS: a number said right after 'private / confirmation / information / open / power number' (प्राइवेट, कन्फर्मेशन, इन्फॉर्मेशन, "
           "ওপেন নম্বর, নম্বর নিন, नंबर लीजिए ...) is a private number, never a train number. Private numbers are 2-3 digits and are often said twice "
           "('85, 85'): write numbers that are spoken separately as separate numbers, never joined into one long number (not 8585, not 21459). "
           "If the other person repeats only the last 2-3 digits of what you heard, that repeat is the private number (e.g. heard 21459, reply '59' -> PN 59).")

DIARIZE_SCHEMA = """Return ONLY JSON:
{"language": "hi|bn|en|mixed", "quality": "good|fair|poor|silent",
 "calls": [ {"call_id": "C1", "start": "mm:ss", "end": "mm:ss",
             "type": "advice|closure|opening|other", "gate_mentioned": "gate no. if spoken else null",
             "utterances": [ {"t": "mm:ss", "speaker": "SM|GM|UNK", "text": "verbatim in original script", "en": "English gloss"} ] } ] }
A 'call' is one continuous telephone exchange; a new call starts after a hang-up / silence / fresh 'hello'. One file may hold several calls to
several gates. Keep every repeat, every number and every 'haan/achha'. Use digits for numbers. If the file is silence/noise only, return calls: []."""

def analyse(wav, sarvam_segs, model=None):
    """One Gemini call: listen to audio + first-pass transcript -> diarized calls WITH SOP evaluation."""
    verbatim = "\n".join(f"[{int(s['start'])//60:02d}:{int(s['start'])%60:02d}] {s['text']}" for s in sarvam_segs)
    rules = [r for r in RULES["rules"] if r.get("enabled", True) and not r.get("sop")]
    prompt = (CONTEXT + "\n\nTASK 1 - TRANSCRIPT: A first-pass verbatim transcript from another engine is given at the end; it is reliable on digits "
              "but has no speakers. Listen to the audio, correct it where the audio clearly differs, split it into calls and label speakers.\n"
              "TASK 2 - SOP CHECK: evaluate every call against the SOP rules below.\n\nSOP RULES:\n" +
              yaml.safe_dump({"required_items": RULES["required_items"], "rules": rules}, allow_unicode=True, sort_keys=False) +
              "\n" + OUTPUT_SCHEMA + "\n\nFIRST-PASS TRANSCRIPT:\n" + (verbatim or "(empty)"))
    return normalise(gemini([{"text": prompt}, audio_part(wav)], json_schema=True, model=model))

def normalise(d):
    """Accept the shapes models actually return: {calls:[...]}, a bare list of calls, or {result:{...}}."""
    if isinstance(d, list):
        d = {"calls": d} if not d or "utterances" in (d[0] or {}) or "call_id" in (d[0] or {}) else (d[0] if isinstance(d[0], dict) else {"calls": []})
    if not isinstance(d, dict): d = {"calls": []}
    if "calls" not in d:
        inner = next((v for v in d.values() if isinstance(v, dict) and "calls" in v), None)
        if inner: d = inner
    d["calls"] = [c for c in (d.get("calls") or []) if isinstance(c, dict)]
    for i, c in enumerate(d["calls"], 1):
        c.setdefault("call_id", f"C{i}"); c["utterances"] = [u for u in (c.get("utterances") or []) if isinstance(u, dict)]
        if not isinstance(c.get("extracted"), dict): c["extracted"] = {}
        c["findings"] = [f for f in (c.get("findings") or []) if isinstance(f, dict)]
    return d

OUTPUT_SCHEMA = """Return ONLY JSON:
{"language": "hi|bn|en|mixed", "quality": "good|fair|poor|silent", "file_notes": "one line about the file as a whole",
 "calls": [ {"call_id": "C1", "start": "mm:ss", "end": "mm:ss", "type": "advice|closure|opening|other", "gate_mentioned": "gate no. if spoken else null",
   "utterances": [ {"t": "mm:ss", "speaker": "SM|GM|UNK", "text": "verbatim, original script", "en": "English gloss"} ],
   "extracted": {"train_number_SM": "...|null", "train_number_GM": "...|null", "train_name_SM": "...|null", "train_name_GM": "...|null",
                 "direction_SM": "UP|DOWN|null", "direction_GM": "UP|DOWN|null", "line_SM": "...|null", "line_GM": "...|null",
                 "gate_closed_said_by_GM": true, "gate_closed_acknowledged_by_SM": true,
                 "pn_SM_given": "...|null", "pn_SM_repeated_by_GM": true, "pn_GM_given": "...|null", "pn_GM_repeated_by_SM": true,
                 "pn_SM_repeated_as": "number the GM actually said back for the SM's PN|null", "pn_GM_repeated_as": "number the SM actually said back for the GM's PN|null",
                 "time_stated": "...|null", "time_SM": "clock time said by the SM, as spoken|null", "time_GM": "clock time said by the GM, as spoken|null",
                 "train_kind": "scheduled|goods|light_engine|departmental|special|unknown",
                 "gate_identified": "...|null", "linked_advice_call": "C1|null",
                 "trains_passed_confirmed_by_GM": "true if, in a gate-opening call, the gateman says all the trains have passed completely (tail lamp / tail board / last vehicle seen, 'chala gaya', 'পাস হয়ে গেছে') | false if he asks to open without saying so | null if not an opening call",
                 "trains_passed_quote": "the gateman's words saying the trains passed, verbatim|null",
                 "opening_requested_by_GM": true, "opening_authorised_by_SM": true},
   "findings": [ {"rule_id": "A1", "status": "ok|breach|observation|needs_listening", "confidence": 0.0-1.0, "t": "mm:ss",
                  "quote": "utterance showing it (original script)", "note": "one line, English"} ],
   "verdict": "pass|fail|needs_listening|not_applicable", "summary": "one line English summary of the call"} ] }
A 'call' is one continuous telephone exchange; a new call starts after a hang-up / silence / fresh 'hello'. One file may hold several calls to
several gates. Keep every repeat, every number and every 'haan/achha'; use digits for numbers. Silence/noise only -> calls: [].
Evaluation: apply only rules whose 'call' matches the call type (or 'any'). 'ok' when satisfied; 'breach' or 'observation' (per the rule's severity)
when clearly not satisfied; 'needs_listening' when too unclear to decide. Train number must match digit-for-digit between SM and GM. Train name may
be a local variant/abbreviation; a goods train (malgadi) without a name is acceptable as the name. For closure calls link the matching advice call
in the same file if any. Never invent content that is not audible. Record exactly what number was said back for each private number (a wrong repeat such as 64 for 46 must be written as heard). time_SM / time_GM only for a clock time actually spoken by that person. train_kind = goods for goods / malgadi / BOXN / light engine / tower car / departmental / special trains."""

WINDOW = 75  # seconds; long files are analysed in windows cut at silences so small models don't truncate

def split_points(segs, dur, win=WINDOW):
    """Cut points near multiples of `win`, placed in the largest Sarvam gap within +-20 s of the target."""
    pts = []; target = win
    while target < dur - 20:
        best, bestgap = None, 0
        for a, b in zip(segs, segs[1:]):
            mid = (a["end"] + b["start"]) / 2; gap = b["start"] - a["end"]
            if abs(mid - target) <= 20 and gap > bestgap: best, bestgap = mid, gap
        pts.append(best if best is not None else target); target = pts[-1] + win
    return pts

def fmt(sec): return f"{int(sec)//60:02d}:{int(sec)%60:02d}"
def tsec(t):
    try: m, s_ = str(t).split(":"); return int(m) * 60 + int(s_)
    except Exception: return 0

OVERLAP = 30  # seconds each window runs past its cut, so a call that straddles the cut is heard to its end

def _train(c):
    x = c.get("extracted") or {}
    return str(x.get("train_number_SM") or x.get("train_number_GM") or "").strip()

def _merge_into(a, b):
    """Join call b (the rest of call a, heard in the next window) into a."""
    last = max([tsec(u.get("t")) for u in a.get("utterances", [])] or [tsec(a.get("start"))])
    a["utterances"] = a.get("utterances", []) + [u for u in b.get("utterances", []) if tsec(u.get("t")) > last]
    a["end"] = fmt(max(tsec(a.get("end")), tsec(b.get("end"))))
    xa, xb = a.setdefault("extracted", {}), b.get("extracted") or {}
    for k, v in xb.items():
        if xa.get(k) in (None, "", False, "null") and v not in (None, "", False, "null"): xa[k] = v
    seen = {(f.get("rule_id"), f.get("t")) for f in a.get("findings") or []}
    a["findings"] = (a.get("findings") or []) + [f for f in b.get("findings") or [] if (f.get("rule_id"), f.get("t")) not in seen]
    a["stitched"] = True

def stitch(calls, cuts):
    """Safety net: join two calls that meet at a window cut when they are the same call split in two
    (overlapping in time, or same type and train with <=3 s between them)."""
    out = []
    for c in sorted(calls, key=lambda c: tsec(c.get("start"))):
        p = out[-1] if out else None
        if p is not None:
            ps, pe, cs = tsec(p.get("start")), tsec(p.get("end")), tsec(c.get("start"))
            near_cut = any(ps - 2 <= k <= tsec(c.get("end")) + 2 for k in cuts)
            same = c.get("type") == p.get("type") and _train(c) and _train(c) == _train(p) and cs - pe <= 3
            if near_cut and (cs < pe or same):
                _merge_into(p, c); continue
        out.append(c)
    for i, c in enumerate(out, 1): c["call_id"] = f"C{i}"
    return out

def analyse_windowed(wav, segs, dur):
    if dur <= WINDOW + 20: return analyse(wav, segs)
    cuts = split_points(segs, dur); pts = [0.0] + cuts + [dur]
    merged = {"language": None, "quality": None, "file_notes": "", "calls": []}
    for a, b in zip(pts, pts[1:]):
        e = min(dur, b + OVERLAP)                      # hear past the cut
        wwav = tname(f"_win_{int(a)}")
        subprocess.run([FFMPEG, "-v", "fatal", "-y", "-i", str(wav), "-ss", f"{a}", "-t", f"{e - a}", str(wwav)], check=True)
        wsegs = [{"start": round(s_["start"] - a, 1), "end": round(s_["end"] - a, 1), "text": s_["text"]} for s_ in segs if a <= s_["start"] < e]
        if not wsegs: continue
        d = analyse(wwav, wsegs)
        merged["language"] = merged["language"] or d.get("language"); merged["quality"] = merged["quality"] or d.get("quality")
        merged["file_notes"] = (merged["file_notes"] + " | " + str(d.get("file_notes") or "")).strip(" |")
        for c in d.get("calls", []):
            if e < dur and tsec(c.get("start")) >= b - a: continue   # starts after the cut: the next window hears it in full
            c["start"] = fmt(tsec(c.get("start")) + a); c["end"] = fmt(tsec(c.get("end")) + a)
            for u in c.get("utterances", []): u["t"] = fmt(tsec(u.get("t")) + a)
            for f in c.get("findings", []) or []: f["t"] = fmt(tsec(f.get("t")) + a)
            merged["calls"].append(c)
    merged["calls"] = stitch(merged["calls"], cuts)
    return merged

def process(src, folder_day=None, drive_id=None, force=False, name=None, reuse_stt=False):
    import common; common._TL.bad_json = 0
    src = pathlib.Path(src); fid = file_id(src)
    with IDX_LOCK: idx = load_json(INDEX, {})
    if idx.get(fid, {}).get("status") == "done" and not force: return fid, "skip"
    if folder_day is None: folder_day = folder_day_from(pathlib.Path(src).parent.parts)
    ident = identify(src, folder_day, name=name)
    with IDX_LOCK:
        idx = load_json(INDEX, {}); idx[fid] = {"src": str(src), "drive_id": drive_id, "station": ident["station"], "gates": ident["gates"], "date": str(ident["date"]), "status": "running"}
        save_json(INDEX, idx)
    try:
        wav = to_wav(src, fid); dur = duration(wav)
        old = DATA / "calls" / f"{fid}.json"
        segs = None
        if reuse_stt and old.exists():          # re-check of the AI step only: keep the speech-to-text already paid for
            try: segs = json.loads(old.read_text(encoding="utf-8")).get("sarvam") or None
            except Exception: segs = None
        if segs is None: segs = sarvam_transcribe(wav)
        diar = analyse_text(segs) if ANALYSIS_MODE == "text" else analyse_windowed(wav, segs, dur)
        ev = diar
        out = {"file_id": fid, "src": str(src), "drive_name": name, "drive_id": drive_id, "station": ident["station"], "gates": ident["gates"],
               "date": str(ident["date"]), "duration": round(dur, 1), "identified": not ident["ambiguous"],
               "language": diar.get("language"), "quality": diar.get("quality"), "file_notes": ev.get("file_notes"), "model": (gemini_info()[0] or "") + (" (flex)" if gemini_info()[1] == "flex" else ""), "tier": gemini_info()[1], "mode": ANALYSIS_MODE, "usage": gemini_info()[2],
               "sarvam": segs, "calls": diar.get("calls", []), "listen_v": 3.1, "processed_at": datetime.datetime.now().isoformat(timespec="seconds")}
        out = evaluate_file(out)
        (DATA / "calls" / f"{fid}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        with IDX_LOCK:
            idx = load_json(INDEX, {}); idx[fid].update(status="done", duration=round(dur, 1), error=None, processed_at=out["processed_at"],
                                                        calls=len(out["calls"]), verdicts=[c.get("verdict") for c in out["calls"]], summary=out["summary"]); save_json(INDEX, idx)
        return fid, "done"
    except Exception as e:
        err = traceback.format_exc()[-800:]
        with IDX_LOCK:
            idx = load_json(INDEX, {}); idx.setdefault(fid, {}).update(status="error", error=err); save_json(INDEX, idx)
        return fid, f"error: {e}"

def iter_inputs(args):
    for a in args:
        p = pathlib.Path(a)
        if p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file() and not f.name.startswith("."): yield f, folder_day_from(f.relative_to(p).parts)
        elif p.is_file(): yield p, None

if __name__ == "__main__":
    force = "--force" in sys.argv; args = [a for a in sys.argv[1:] if a != "--force"]
    for f, fd in iter_inputs(args):
        t0 = datetime.datetime.now(); fid, st = process(f, fd, force=force)
        print(f"{st:8s} {fid} {f.name}  ({(datetime.datetime.now()-t0).seconds}s)", flush=True)
