import os, json, time, base64, pathlib, subprocess, hashlib, shutil, wave, requests, yaml, threading
_TL = threading.local()   # per-thread record of the model / tier / tokens of the last Gemini call (clips run in parallel)
def tname(stem, ext="wav"):
    """A temp file name of its own for each worker thread."""
    return DATA / "wav" / f"{stem}_{threading.get_ident()}.{ext}"

def _ffmpeg():
    exe = shutil.which("ffmpeg")
    if exe: return exe
    try:
        import imageio_ffmpeg; return imageio_ffmpeg.get_ffmpeg_exe()      # bundled with pip, works on any PC
    except Exception: raise SystemExit("ffmpeg not found: run setup.bat (installs imageio-ffmpeg) or install ffmpeg")
FFMPEG = _ffmpeg()

HERE = pathlib.Path(__file__).resolve().parent
CFG = HERE / "config"; DATA = HERE / "data"; (DATA / "wav").mkdir(parents=True, exist_ok=True); (DATA / "calls").mkdir(exist_ok=True)
for cand in [HERE / "keys.env", HERE.parent / "keys.env"]:
    if cand.exists():
        for line in cand.read_text().splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1); os.environ.setdefault(k.strip(), v.strip())
        break
SETTINGS = yaml.safe_load(open(CFG / "settings.yaml")) if (CFG / "settings.yaml").exists() else {}
GEMINI_MODELS = SETTINGS.get("gemini_models", ["gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"])
# Flex = same model at half price, answered with lower priority (Google: usually minutes). If Flex is busy or slow the same
# request is sent at once on the normal tier, so no clip is lost; after FLEX_GIVE_UP misses in one run, the run stays on normal.
GEMINI_TIER = str(SETTINGS.get("gemini_tier", "standard")).lower()
FLEX_WAIT = int(SETTINGS.get("flex_wait_seconds", 240))
FLEX_GIVE_UP = int(SETTINGS.get("flex_give_up_after", 2))
FLEX = {"used": 0, "fallback": 0, "off": GEMINI_TIER != "flex", "why": ""}

def _flex_post(m, body):
    """One Flex attempt. Returns the response, or None when Flex is busy / slow / refused (caller then uses the normal tier)."""
    if FLEX["off"]: return None
    fb = dict(body); fb["service_tier"] = "flex"
    try:
        r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent",
                          headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]}, json=fb, timeout=FLEX_WAIT)
    except requests.exceptions.RequestException as e:
        r, why = None, f"no answer in {FLEX_WAIT}s"
    else:
        if r.status_code == 200: FLEX["used"] += 1; return r
        if r.status_code == 400 and "service_tier" in r.text.lower():      # field not accepted -> never try Flex again
            FLEX["off"], FLEX["why"] = True, "Flex not accepted by the API: " + r.text[:120]; print(FLEX["why"], flush=True); return None
        if r.status_code == 429 and "PerDay" in r.text: return r          # daily quota: let the caller move to the next model
        why = f"HTTP {r.status_code}"
    FLEX["fallback"] += 1
    if FLEX["fallback"] >= FLEX_GIVE_UP and not FLEX["off"]:
        FLEX["off"], FLEX["why"] = True, f"Flex busy/slow {FLEX['fallback']} times - normal tier for the rest of this run"
        print(FLEX["why"], flush=True)
    else: print(f"Flex {why} - this clip goes on the normal tier", flush=True)
    return None
GEMINI_MODEL = GEMINI_MODELS[0]
ANALYSIS_MODE = SETTINGS.get("analysis_mode", "audio")            # audio = Gemini listens + rewrites; text = Gemini labels Sarvam lines only
TEXT_MODELS = SETTINGS.get("text_models", GEMINI_MODELS)
RULES = yaml.safe_load(open(CFG / "rules.yaml", encoding="utf-8"))

INDEX = DATA / "index.json"      # {file_id: {src, drive_id, station, gates, date, duration, status, error, processed_at}}
REVIEWS = DATA / "reviews.json"  # {"file_id|call_id|rule_id": {decision, note, at}}

def load_json(p, default):
    try: return json.loads(p.read_text(encoding="utf-8"))
    except Exception: return default

def save_json(p, obj):
    tmp = p.with_suffix(".tmp"); tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8"); tmp.replace(p)

def file_id(path):
    h = hashlib.sha1(); h.update(pathlib.Path(path).read_bytes()); return h.hexdigest()[:12]

def to_wav(src, fid):
    out = DATA / "wav" / f"{fid}.wav"
    if not out.exists():
        subprocess.run([FFMPEG, "-v", "fatal", "-y", "-i", str(src), "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(out)], check=True)
    return out

def duration(p):
    """Duration of a WAV file (pipeline converts everything to 16 kHz WAV first)."""
    with wave.open(str(p)) as w: return w.getnframes() / float(w.getframerate())

# ---------- Sarvam ----------
KEYTERMS = ["LC gate","gate closed","gate band","private number","UP line","DN line","Down line","reverse line","Express","Passenger",
            "Local","EMU","MEMU","malgadi","goods","Rampurhat","Nalhati","Murarai","Azimganj","Katwa","Bardhaman","Howrah","Sahibganj",
            "Malda","Bolpur","Sainthia","Pakur","Mayurakshi","Ganadevta","Hatebazare","Intercity","line clear","boom","gate open",
            "train number","station master","gateman","confirmation","information","time"]

def sarvam_transcribe(wav, maxsec=28):
    d = duration(wav); segs = []; t = 0.0; i = 0
    tmp = tname("_chunk")
    while t < d:
        if d <= maxsec: q = wav
        else:
            subprocess.run([FFMPEG,"-v","fatal","-y","-i",str(wav),"-ss",f"{t}","-t",f"{maxsec}",str(tmp)], check=True); q = tmp
        for attempt in range(4):
            r = requests.post("https://api.sarvam.ai/speech-to-text", headers={"api-subscription-key": os.environ["SARVAM_API_KEY"]},
                files={"file": (q.name, open(q, "rb"), "audio/wav")},
                data={"model": "saaras:v4", "language_code": "unknown", "with_timestamps": "true", "keyterms": json.dumps(KEYTERMS)}, timeout=120)
            if r.status_code in (429, 503): time.sleep(5 * (attempt + 1)); continue
            break
        if r.status_code in (401, 402, 403):
            raise SpeechCreditExhausted(f"SpeechCreditExhausted: Sarvam speech-to-text refused the request ({r.status_code} {r.reason}) - credit exhausted or key invalid")
        r.raise_for_status(); j = r.json(); ts = j.get("timestamps") or {}
        words, st, en = ts.get("words") or [], ts.get("start_time_seconds") or [], ts.get("end_time_seconds") or []
        if words:
            for w, s, e in zip(words, st, en): segs.append({"start": round(t + s, 1), "end": round(t + e, 1), "text": w})
        elif j.get("transcript", "").strip():
            segs.append({"start": round(t, 1), "end": round(min(t + maxsec, d), 1), "text": j["transcript"]})
        t += maxsec; i += 1
    return segs

class SpeechCreditExhausted(Exception): pass

# ---------- Gemini ----------
class QuotaExhausted(Exception): pass

def parse_json(txt):
    """Parse model JSON tolerant of ```json fences or text around the object; None if impossible."""
    t = (txt or "").strip()
    if t.startswith("```"): t = t.strip("`"); t = t[4:] if t.lower().startswith("json") else t
    try: return json.loads(t)
    except Exception: pass
    a, b = t.find("{"), t.rfind("}")
    if a != -1 and b > a:
        try: return json.loads(t[a:b+1])
        except Exception: return None
    return None

def gemini(parts, json_schema=False, model=None, thinking="low"):
    """Call Gemini; on daily-quota 429 fall through the model list. Returns text or parsed JSON. Records model used in gemini.last_model."""
    models = [model] if model else GEMINI_MODELS
    for m in models:
        body = {"contents": [{"parts": parts}], "generationConfig": {"temperature": 0.1, "maxOutputTokens": 16000, "thinkingConfig": {"thinkingLevel": thinking}}}
        if json_schema: body["generationConfig"]["responseMimeType"] = "application/json"
        last = _flex_post(m, body); _TL.tier = gemini.last_tier = "flex" if (last is not None and last.status_code == 200) else "standard"
        for attempt in range(0 if last is not None else 5):
            try:
                r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent",
                                  headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]}, json=body, timeout=300)
            except requests.exceptions.RequestException as e:
                time.sleep(10); continue
            last = r
            if r.status_code == 400 and "thinking" in r.text.lower():
                body["generationConfig"].pop("thinkingConfig", None); continue
            if r.status_code == 429 and "PerDay" in r.text: break          # daily quota -> next model
            if r.status_code in (429, 500, 503): time.sleep(15 * (attempt + 1)); continue
            break
        if last is None or (last.status_code == 429 and "PerDay" in last.text):
            continue
        if last.status_code != 200: raise RuntimeError(f"Gemini {m} HTTP {last.status_code}: {last.text[:300]}")
        j = last.json(); _TL.model = gemini.last_model = m; _TL.usage = gemini.last_usage = j.get("usageMetadata", {})
        try: txt = "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"])
        except Exception: txt = ""
        if not json_schema: return txt
        parsed = parse_json(txt)
        if parsed is not None: return parsed
        bad_json = getattr(_TL, "bad_json", 0) + 1; _TL.bad_json = bad_json
        if bad_json <= 2:                                   # empty / cut-off reply: try again (same model once, then next)
            time.sleep(3); return gemini(parts, json_schema, model=m if bad_json == 1 else None, thinking=thinking) if not model else gemini(parts, json_schema, model, thinking=thinking)
        _TL.bad_json = 0
        raise RuntimeError(f"Gemini {m} returned no valid JSON (finish: {j.get('candidates',[{}])[0].get('finishReason')}): {txt[:150]!r}")
    raise QuotaExhausted("All Gemini models have hit their daily free quota; re-run tomorrow or add a paid key.")
gemini.last_model = None
gemini.last_tier = "standard"
gemini.last_usage = {}
def gemini_info():
    """(model, tier, usage) of the last Gemini call made by THIS thread."""
    return getattr(_TL, "model", None), getattr(_TL, "tier", "standard"), getattr(_TL, "usage", {})

def audio_part(wav):
    return {"inline_data": {"mime_type": "audio/wav", "data": base64.b64encode(pathlib.Path(wav).read_bytes()).decode()}}


def source_folder_id():
    """S&T voice-logger folder: env DRIVE_FOLDER_ID, else the register sheet's Config tab (source_folder_id), else settings.yaml."""
    fid = os.environ.get("DRIVE_FOLDER_ID") or SETTINGS.get("drive_folder_id")
    if not fid:
        try:
            import gstore; fid = gstore.config().get("source_folder_id")
        except Exception: fid = None
    if not fid: raise SystemExit("The S&T folder id is not set (register sheet, tab Config, key source_folder_id).")
    return fid
