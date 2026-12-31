"""Pull new voice-logger files from the shared Google Drive folder into data/inbox/<YYYY-MM>/<day folder>/.
First run opens a browser for Google sign-in (your own account); the token is cached in config/token.json.
Usage: python drive_sync.py            -> download new files, then process them
       python drive_sync.py --list     -> only list what is on Drive"""
import sys, io, re, pathlib, json, datetime
from common import *
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
INBOX = DATA / "inbox"; INBOX.mkdir(exist_ok=True)
SEEN = DATA / "drive_seen.json"     # {drive_file_id: {"name":..., "path":..., "modifiedTime":...}}
AUDIO_EXT = {".wav", ".mp4", ".mpeg", ".mpg", ".m4a", ".opus", ".aac", ".mp3", ".ogg", ".amr", ".3gp", ".webm", ""}

def service():
    tok = CFG / "token.json"; creds = None
    if tok.exists(): creds = Credentials.from_authorized_user_file(str(tok), SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token: creds.refresh(Request())
        else:
            cred_file = next((p for p in [CFG / "credentials.json", HERE.parent / "credentials.json"] if p.exists()), None)
            if not cred_file: sys.exit("credentials.json not found in lc_audit/config or Misc. See README.")
            creds = InstalledAppFlow.from_client_secrets_file(str(cred_file), SCOPES).run_local_server(port=0)
        tok.write_text(creds.to_json())
    return build("drive", "v3", credentials=creds, cache_discovery=False)

def walk(svc, folder_id, rel=""):
    """Yield (file_meta, relative_path) for every file under folder_id, recursively."""
    page = None
    while True:
        res = svc.files().list(q=f"'{folder_id}' in parents and trashed=false", fields="nextPageToken, files(id,name,mimeType,size,createdTime,modifiedTime,md5Checksum)",
                               pageSize=1000, pageToken=page, supportsAllDrives=True, includeItemsFromAllDrives=True).execute()
        for f in res.get("files", []):
            if f["mimeType"] == "application/vnd.google-apps.folder": yield from walk(svc, f["id"], rel + f["name"] + "/")
            else: yield f, rel
        page = res.get("nextPageToken")
        if not page: break

BAD_CHARS = re.compile(r'[\\/:*?"<>|]')

def safe_name(name):
    """Drive names may contain / : etc. which Windows forbids; replace them with _ for the local copy (original kept for identification)."""
    return BAD_CHARS.sub("_", name).strip().rstrip(".") or "unnamed"

MONTHS = ["JAN","FEB","MAR","APR","MAY","JUN","JUL","AUG","SEP","OCT","NOV","DEC"]

def month_of(rel, name):
    """'YYYY-MM' of a Drive file: from its day folder, else its month folder ('OCT 2026', 'July 2026'), else the date in its name."""
    from identify import folder_day_from, find_date, norm
    parts = tuple(p for p in rel.strip("/").split("/") if p)
    fd = folder_day_from(parts)
    if fd: return fd.strftime("%Y-%m")
    for p in reversed(parts):
        m = re.match(r"\s*([A-Za-z]{3})[A-Za-z]*\s+(20\d{2})", p)
        if m and m.group(1).upper() in MONTHS: return f"{m.group(2)}-{MONTHS.index(m.group(1).upper())+1:02d}"
    dt = find_date(norm(name.replace("/", "_")))
    return dt.strftime("%Y-%m") if dt else None

LISTING = DATA / "drive_listing.json"   # every audio file on Drive (name + folder), used by coverage.py without downloading

def date_of(rel, name):
    """Recording date of a Drive file (from its name, else its day folder)."""
    from identify import identify, folder_day_from
    return identify(rel + name, folder_day_from(tuple(p for p in rel.strip("/").split("/") if p)), name=name)["date"]

def sync(download=True, since=None, dates=None):
    """dates: optional set of datetime.date - only files recorded on these dates are downloaded."""
    """since: 'YYYY-MM' - files in month folders before this are recorded as seen without downloading."""
    svc = service(); seen = load_json(SEEN, {}); new = []; listing = []
    for f, rel in walk(svc, source_folder_id()):
        if pathlib.Path(f["name"]).suffix.lower() not in AUDIO_EXT: continue
        listing.append({"id": f["id"], "name": f["name"], "rel": rel, "createdTime": f.get("createdTime"), "modifiedTime": f["modifiedTime"], "size": f.get("size")})
        if since and f["id"] not in seen:
            ym = month_of(rel, f["name"])
            if ym is None or ym < since:
                seen[f["id"]] = {"name": f["name"], "rel": rel, "modifiedTime": f["modifiedTime"], "skipped": "before " + since}; continue
        if dates is not None and date_of(rel, f["name"]) not in dates: continue
        dest = INBOX / rel / safe_name(f["name"])
        prev = seen.get(f["id"], {})
        if prev.get("modifiedTime") == f["modifiedTime"] and (prev.get("skipped") or prev.get("path") == str(dest)): continue
        if download:
            dest.parent.mkdir(parents=True, exist_ok=True)
            req = svc.files().get_media(fileId=f["id"], supportsAllDrives=True)
            with io.FileIO(dest, "wb") as fh:
                dl = MediaIoBaseDownload(fh, req); done = False
                while not done: _, done = dl.next_chunk()
            seen[f["id"]] = {"name": f["name"], "rel": rel, "path": str(dest), "modifiedTime": f["modifiedTime"], "downloaded": datetime.datetime.now().isoformat(timespec="seconds")}
            save_json(SEEN, seen)
        new.append((dest, rel, f["id"], f["name"]))
        print(("got  " if download else "new  ") + rel + f["name"], flush=True)
    save_json(LISTING, listing); save_json(SEEN, seen)
    return new

if __name__ == "__main__":
    since = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--since=")), SETTINGS.get("process_from"))
    if "--list" in sys.argv:
        new = sync(download=False, since=since); print(f"{len(new)} file(s) would be downloaded")
    else:
        new = sync(download=True, since=since)
        print(f"{len(new)} new file(s)")
        if new:
            from pipeline import process
            from identify import folder_day_from
            for dest, rel, drive_id, name in new:
                fid, st = process(dest, folder_day_from(tuple(rel.strip("/").split("/"))), drive_id=drive_id, name=name)
                print(f"{st:8s} {dest.name}", flush=True)
