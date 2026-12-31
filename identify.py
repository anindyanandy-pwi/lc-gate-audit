"""Identify station, gates and date from voice-logger file names (free-form, as uploaded by S&T)."""
import re, csv, pathlib, datetime
from collections import defaultdict

HERE = pathlib.Path(__file__).resolve().parent
GATES = list(csv.DictReader(open(HERE / "config" / "gates.csv", encoding="utf-8")))
STATIONS = sorted({g["station"] for g in GATES if g["station"]}, key=len, reverse=True)
BY_STATION = defaultdict(list)
for g in GATES: BY_STATION[g["station"]].append(g["lc_no"])
# aliases: words in file names that mean a station
STATION_ALIAS = {"TBAE": "MUG", "NORTHRPH": "RPH", "RPHNORTH": "RPH", "RPHSOUTH": "RPH", "RPHLC": "RPH"}
SEP = r"[\s_./\-]*"

def gate_regex(lc):
    """'24/A/2' -> regex tolerant of _ . / - separators; '31C' also matches plain '31' when station known."""
    parts = re.split(r"[/]", lc)
    core = SEP.join(re.escape(p) for p in parts)
    return re.compile(r"(?<![0-9A-Z])" + core + r"(?![0-9])", re.I)

def norm(name):
    name = name.replace("/", "_")
    name = re.sub(r"\(\d+\)|_\(\d+\)|_(?=\s|$)", " ", name)          # drive duplicate suffixes (1), _(2)
    return re.sub(r"\.(wav|mp4|mpeg|mpg|m4a|opus|aac|mp3)$", "", name, flags=re.I)

def find_date(name, folder_day=None):
    """Return ISO date from file name; fall back to folder day."""
    s = name
    for pat, fmt in [(r"(20\d{2})[-.]?(\d{2})[-.]?(\d{2})", "ymd"),      # 20261104 / 2026-11-04 / 2026.11.09
                     (r"DT\s?(\d{2})(\d{2})(20\d{2})", "dmy"),            # DT04112026
                     (r"DT\s?(\d{2})(\d{2})(\d{2})(?!\d)", "dmy2"),      # DT051126
                     (r"(?<!\d)(\d{1,2})[-_](\d{1,2})[-_](\d{2})(?!\d)", "dmy2"),  # 02_11_26, 06-11-26
                     (r"PRGR(\d{2})(\d{2})(\d{2})\d{6}", "ymd2")]:
        m = re.search(pat, s)
        if m:
            a, b, c = m.groups()
            try:
                if fmt == "ymd": return datetime.date(int(a), int(b), int(c))
                if fmt == "ymd2": return datetime.date(2000+int(a), int(b), int(c))
                if fmt == "dmy": return datetime.date(int(c), int(b), int(a))
                if fmt == "dmy2": return datetime.date(2000+int(c), int(b), int(a))
            except ValueError: pass
    # dates written with the month as a word: 2ND NOV, 17 Nov, 17-Nov-2026, 17nov26, Nov17, NOV 17 2026
    mon = r"(JANUARY|FEBRUARY|MARCH|APRIL|JUNE|JULY|AUGUST|SEPTEMBER|OCTOBER|NOVEMBER|DECEMBER|JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEPT|SEP|OCT|NOV|DEC)(?![A-Z])"
    for pat, order in [(r"(?<!\d)(\d{1,2})\s*(?:ST|ND|RD|TH)?[\s_.\-/]*" + mon + r"(?:[\s_.\-/,]*(20\d{2}|\d{2})(?!\d))?", "dmy"),
                       (r"(?<![A-Z])" + mon + r"[\s_.\-/]*(\d{1,2})(?:ST|ND|RD|TH)?(?!\d)(?:[\s_.\-/,]*(20\d{2})(?!\d))?", "mdy")]:
        m = re.search(pat, s, re.I)
        if m:
            g = m.groups()
            day, mname, yr = (g[0], g[1], g[2]) if order == "dmy" else (g[1], g[0], g[2])
            month = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"].index(mname.upper()[:3]) + 1
            if yr: year = int(yr) + (2000 if len(yr) == 2 else 0)
            elif folder_day: year = folder_day.year
            else:
                today = datetime.date.today(); year = today.year
                if (month, int(day)) > (today.month, today.day + 1): year -= 1
            try: return datetime.date(year, month, int(day))
            except ValueError: pass
    return folder_day

def load_channel_map():
    """config/channel_map.csv: station,token,lc_no  - maps logger channel names (e.g. TKP Gate6) to LC numbers."""
    f = HERE / "config" / "channel_map.csv"; m = defaultdict(list)
    if f.exists():
        for r in csv.DictReader(open(f, encoding="utf-8")):
            if r.get("lc_no", "").strip(): m[(r["station"].strip().upper(), r["token"].strip().upper())].append(r["lc_no"].strip())
    return m
CHANNEL_MAP = load_channel_map()
CHANNEL_RX = re.compile(r"_(?:In|Out)_((?:LC)?\d+[A-Z]?|Gate\d+|[\d,]+)", re.I)

def identify(path, folder_day=None, name=None):
    raw = name or pathlib.Path(path).name
    name = norm(raw)
    up = name.upper()
    station = None
    m = re.match(r"([A-Z]{2,5})\d*_", up)             # logger exports: TKP000_..., SDI1_..., MGAE_...
    if m and m.group(1) in BY_STATION: station = m.group(1)
    m = re.match(r"([A-Z]{2,5})\d{12}$", up)          # MGAE260818030849 / PRGR261101050602
    if m and m.group(1) in BY_STATION: station = m.group(1)
    if not station:
        for alias, st in STATION_ALIAS.items():
            if alias in up: station = st; break
    chan = CHANNEL_RX.search(name)
    if station and chan and (station, chan.group(1).upper()) in CHANNEL_MAP:
        return dict(file=str(path), station=station, gates=CHANNEL_MAP[(station, chan.group(1).upper())], date=find_date(name, folder_day),
                    ambiguous=False, channel=chan.group(1))
    if not station:
        for st in STATIONS:
            if re.search(r"(?<![A-Z])" + st + r"(?![A-Z])", up): station = st; break
    # gate tokens
    body = re.sub(r"(20\d{2}[-.]?\d{2}[-.]?\d{2}|DT\s?\d{6,8}|\d{1,2}[-_]\d{1,2}[-_]\d{2}(?!\d)|PRGR\d+|_\d{6}_|at \d{2}\.\d{2}\.\d{2}|AUD|Out|In|Gate\d(?![\d,])|LC|GATE|GT|NO|Voice recording|connected with|Date)", " ", name, flags=re.I)
    # expand "24_A_2,4,5" -> 24_A_2 24_A_4 24_A_5 ; "29,30,31" stays
    m = re.search(r"(\d+[\s_./-]*[A-Z][\s_./-]*)(\d)((?:,\s*\d)+)", body, re.I)
    if m: body = body.replace(m.group(0), " ".join(m.group(1)+d for d in [m.group(2)]+re.findall(r"\d", m.group(3))))
    for g in GATES:   # aliases like 22/7/C/E -> 22/7, 24/9 -> 24/1/9 (only when that station or no station is known)
        for al in filter(None, (g.get("aliases") or "").split(";")):
            if (not station or station == g["station"]) and gate_regex(al).search(body):
                body = gate_regex(al).sub(" ", body); station = station or g["station"]
                return dict(file=str(path), station=g["station"], gates=[g["lc_no"]], date=find_date(name, folder_day), ambiguous=False,
                            channel=chan.group(1) if chan else None)
    candidates = BY_STATION[station] if station else [g["lc_no"] for g in GATES]
    found = []
    for lc in sorted(candidates, key=len, reverse=True):
        rx = gate_regex(lc)
        if rx.search(body): found.append(lc); body = rx.sub(" ", body); continue
        if station and lc.endswith("C") and re.search(r"(?<![0-9A-Z])" + lc[:-1] + r"(?![0-9])", body):  # '31' for '31C'
            found.append(lc); body = re.sub(r"(?<![0-9A-Z])" + lc[:-1] + r"(?![0-9])", " ", body)
    if not station and found:
        sts = {g["station"] for g in GATES if g["lc_no"] in found}
        station = sts.pop() if len(sts) == 1 else None
    # station with a single gate (PRGR->27) or a logger channel serving all its gates (RPH 29/30/31)
    if station and not found and len(BY_STATION[station]) == 1:   # single-gate station (PRGR->27, NHT->2, ...)
        found = BY_STATION[station][:]
    if station == "RPH" and not found and not chan: found = BY_STATION["RPH"][:]   # RPHLC29,30,31 style
    ambiguous = not station or not found
    return dict(file=str(path), station=station, gates=found, date=find_date(name, folder_day), ambiguous=ambiguous,
                channel=chan.group(1) if chan else None)

MONTHS = ["JAN","FEB","MAR","APR","MAY","JUN","JUL","AUG","SEP","OCT","NOV","DEC"]

def folder_day_from(parts):
    """Day from folder names: '05 Nov', '1 aug 2026', '9 Nov', '06.08.26', '18.7.2026', '15.10.2026'. Year from any part with 20xx."""
    year = next((int(m.group()) for q in parts for m in [re.search(r"20\d{2}", q)] if m), datetime.date.today().year)
    for p in reversed(parts):
        m = re.match(r"\s*(\d{1,2})[.\-_/](\d{1,2})[.\-_/](\d{2}|\d{4})\s*$", p)
        if m:
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3)); y = y + 2000 if y < 100 else y
            try: return datetime.date(y, mo, d)
            except ValueError: pass
        m = re.match(r"\s*(\d{1,2})\s*(?:st|nd|rd|th)?\s*(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)", p, re.I)
        if m:
            try: return datetime.date(year, MONTHS.index(m.group(2).upper()) + 1, int(m.group(1)))
            except ValueError: pass
    return None

if __name__ == "__main__":
    import sys, json
    root = pathlib.Path(sys.argv[1])
    for f in sorted(root.rglob("*")):
        if f.is_file():
            r = identify(f, folder_day_from(f.relative_to(root).parts))
            flag = "??" if r["ambiguous"] else "  "
            print(f"{flag} {r['date']} {str(r['station']):6s} {','.join(r['gates']):18s} {f.relative_to(root)}")
