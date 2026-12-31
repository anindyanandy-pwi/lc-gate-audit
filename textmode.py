"""Text-only analysis: Gemini reads Sarvam's numbered lines (no audio) and returns only speaker labels, call boundaries and the
extracted items. Output is much smaller than the audio mode, so it is several times cheaper. Produces the same structure as the audio mode."""
import json, re
from common import *

TEXT_PROMPT = """Indian Railways telephone/voice-logger recording, Howrah division. Speakers: Station Master (SM) and Level-Crossing
Gateman/Gatemen (GM). Hindi, Bengali, English, code-mixed. Below is a machine transcript split into numbered lines (one engine, reliable on
digits, no speaker labels). Do NOT rewrite the text. Return ONLY compact JSON:
{"language":"hi|bn|en|mixed","quality":"good|fair|poor|silent","file_notes":"short",
 "speakers":"string with one letter per line in order: S=SM, G=GM, U=unclear (e.g. 'SGSGGU')",
 "calls":[{"call_id":"C1","from":1,"to":7,"type":"advice|closure|opening|other","gate_mentioned":"no.|null",
   "extracted":{"train_number_SM":"","train_number_GM":"","train_name_SM":"","train_name_GM":"","direction_SM":"UP|DOWN|","direction_GM":"",
                "pn_SM_given":"","pn_GM_given":"","time_stated":"","gate_identified":"","linked_advice_call":""},
   "discipline_ok":true,"clarity_ok":true,"summary":"one short English line"}]}
Rules: a line can belong to only one call; a new call starts at a fresh 'hello' / new gate / after closure. advice = SM informs train & asks to
close; closure = GM reports gate closed; opening = gate may be opened. Use "" for anything not said. Keep numbers exactly as written."""

def fmt(sec): return f"{int(sec)//60:02d}:{int(sec)%60:02d}"

def lines_from(segs):
    """Sarvam returns ~28 s chunks with one utterance per line; split them and spread the chunk's time span across its lines."""
    out = []
    for sg in segs:
        txt = (sg.get("text") or "").strip()
        if not txt: continue
        parts = [p.strip() for p in txt.split("\n") if p.strip()]
        if len(parts) == 1:   # no line breaks: split on sentence ends (। ? .) but keep short numbers together
            parts = [p.strip() for p in re.split(r"(?<=[।?!])\s+|(?<=[a-z]\.)\s+", txt) if p.strip()] or [txt]
        st, en = float(sg.get("start", 0)), float(sg.get("end", sg.get("start", 0)))
        total = sum(len(p) for p in parts) or 1; acc = 0
        for p in parts:
            out.append({"t": fmt(st + (en - st) * acc / total), "text": p}); acc += len(p)
    return out

def analyse_text(segs, model=None):
    lines = lines_from(segs)
    if not lines: return {"calls": [], "quality": "silent", "file_notes": "no speech"}
    numbered = "\n".join(f"{i}. [{l['t']}] {l['text']}" for i, l in enumerate(lines, 1))
    models = [model] if model else TEXT_MODELS
    last_err = None
    for m in models:
        try:
            r = gemini([{"text": TEXT_PROMPT + "\n\nTRANSCRIPT:\n" + numbered}], json_schema=True, model=m, thinking="minimal")
            break
        except QuotaExhausted as e: last_err = e; continue
    else: raise last_err or QuotaExhausted("no text model available")
    analyse_text.last_raw = r
    if isinstance(r, list):      # models sometimes wrap the object in a list, or return the calls list directly
        r = r[0] if len(r) == 1 and isinstance(r[0], dict) and "calls" in r[0] else {"calls": r}
    if isinstance(r, dict) and "calls" not in r:
        r = next((v for v in r.values() if isinstance(v, dict) and "calls" in v), r)
    spk = (r.get("speakers") or "").upper()
    lab = {"S": "SM", "G": "GM"}
    calls = []
    for i, c in enumerate(r.get("calls") or [], 1):
        if not isinstance(c, dict): continue
        a = max(1, int(c.get("from") or 1)); b = min(len(lines), int(c.get("to") or len(lines)))
        utt = [{"t": lines[k-1]["t"], "speaker": lab.get(spk[k-1] if k-1 < len(spk) else "U", "UNK"), "text": lines[k-1]["text"], "en": ""} for k in range(a, b+1)]
        x = {k: (v if v not in ("", None) else None) for k, v in (c.get("extracted") or {}).items()}
        findings = []
        if "discipline_ok" in c: findings.append({"rule_id": "G3", "status": "ok" if c["discipline_ok"] else "observation", "confidence": 0.6, "t": utt[0]["t"] if utt else "00:00", "quote": "", "note": "model judgement"})
        if "clarity_ok" in c: findings.append({"rule_id": "G4", "status": "ok" if c["clarity_ok"] else "observation", "confidence": 0.6, "t": utt[0]["t"] if utt else "00:00", "quote": "", "note": "model judgement"})
        calls.append({"call_id": c.get("call_id") or f"C{i}", "start": utt[0]["t"] if utt else "00:00", "end": utt[-1]["t"] if utt else "00:00",
                      "type": c.get("type", "other"), "gate_mentioned": c.get("gate_mentioned"), "utterances": utt, "extracted": x,
                      "findings": findings, "summary": c.get("summary")})
    return {"language": r.get("language"), "quality": r.get("quality"), "file_notes": r.get("file_notes"), "calls": calls}
