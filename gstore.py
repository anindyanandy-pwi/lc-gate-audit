"""Google Drive + Sheets storage for the cloud run.
All results live in the signed-in user's own Drive:
  LC Audit Data/            (root folder, created by this tool)
    calls/<file_id>.json    full result per recording (transcript, findings)
    audio/<file_id>.mp3     compressed audio for the web page player
    state/index.json        which Drive source files are done
    state/drive_listing.json
    reports/*.xlsx          Excel exports (register, coverage + dated snapshots)
  LC Audit - Register       Google Sheet: Exceptions (+ review decisions), Calls, Coverage, Meta
Credentials come from env GOOGLE_CREDENTIALS / GOOGLE_TOKEN (GitHub secrets) or config/credentials.json + config/token.json."""
import os, io, json, pathlib, socket
socket.setdefaulttimeout(90)   # Google client has no timeout by default; a stalled connection would hang the run
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload, MediaFileUpload, MediaIoBaseUpload

HERE = pathlib.Path(__file__).resolve().parent
SCOPES = ["https://www.googleapis.com/auth/drive.readonly", "https://www.googleapis.com/auth/drive.file"]
ROOT_NAME = "LC Audit Data"; SHEET_NAME = "LC Audit - Register"
FOLDER = "application/vnd.google-apps.folder"

def creds():
    tok = os.environ.get("GOOGLE_TOKEN") or (HERE / "config" / "token.json").read_text()
    c = Credentials.from_authorized_user_info(json.loads(tok))
    if not c.valid: c.refresh(Request())
    return c

import threading
_svc = threading.local()    # one Google client per thread: the client library is not safe to share between threads
_cred = {}; _cred_lock = threading.Lock()
def _creds():
    with _cred_lock:
        if "c" not in _cred or not _cred["c"].valid: _cred["c"] = creds()
        return _cred["c"]
def drive():
    if not hasattr(_svc, "d"): _svc.d = build("drive", "v3", credentials=_creds(), cache_discovery=False)
    return _svc.d
def sheets():
    if not hasattr(_svc, "s"): _svc.s = build("sheets", "v4", credentials=_creds(), cache_discovery=False)
    return _svc.s

def _find(name, parent=None, mime=None, app_key=None):
    q = [f"name = '{name}'", "trashed = false"]
    if parent: q.append(f"'{parent}' in parents")
    if mime: q.append(f"mimeType = '{mime}'")
    if app_key: q.append(f"appProperties has {{ key='lcaudit' and value='{app_key}' }}")
    r = drive().files().list(q=" and ".join(q), fields="files(id,name)", pageSize=10).execute(num_retries=4).get("files", [])
    return r[0]["id"] if r else None

def folder(name, parent=None, app_key=None):
    fid = _find(name, parent, FOLDER, app_key)
    if fid: return fid
    body = {"name": name, "mimeType": FOLDER}
    if parent: body["parents"] = [parent]
    if app_key: body["appProperties"] = {"lcaudit": app_key}
    return drive().files().create(body=body, fields="id").execute(num_retries=4)["id"]

_ids = {}
def ids():
    if not _ids:
        root = folder(ROOT_NAME, app_key="root")
        _ids.update(root=root, calls=folder("calls", root), audio=folder("audio", root), state=folder("state", root), reports=folder("reports", root))
    return _ids

def list_names(parent):
    out, page = {}, None
    while True:
        r = drive().files().list(q=f"'{parent}' in parents and trashed=false", fields="nextPageToken, files(id,name,modifiedTime)",
                                 pageSize=1000, pageToken=page).execute(num_retries=4)
        for f in r.get("files", []): out[f["name"]] = f
        page = r.get("nextPageToken")
        if not page: return out

def put_bytes(parent, name, data, mime, existing_id=None):
    media = MediaIoBaseUpload(io.BytesIO(data), mimetype=mime, resumable=False)
    fid = existing_id or _find(name, parent)
    if fid: return drive().files().update(fileId=fid, media_body=media, fields="id").execute(num_retries=4)["id"]
    return drive().files().create(body={"name": name, "parents": [parent]}, media_body=media, fields="id").execute(num_retries=4)["id"]

def put_file(parent, name, path, mime, existing_id=None):
    return put_bytes(parent, name, pathlib.Path(path).read_bytes(), mime, existing_id)

def get_bytes(file_id, supports_all=False):
    buf = io.BytesIO(); req = drive().files().get_media(fileId=file_id, supportsAllDrives=supports_all)
    dl = MediaIoBaseDownload(buf, req); done = False
    while not done: _, done = dl.next_chunk(num_retries=4)
    return buf.getvalue()

def get_json(parent, name, default):
    fid = _find(name, parent)
    if not fid: return default
    try: return json.loads(get_bytes(fid).decode("utf-8"))
    except Exception: return default

def put_json(parent, name, obj):
    return put_bytes(parent, name, json.dumps(obj, ensure_ascii=False, indent=1).encode("utf-8"), "application/json")

# ---------------- Sheet ----------------
def spreadsheet_id():
    sid = _find(SHEET_NAME, ids()["root"], "application/vnd.google-apps.spreadsheet")
    if sid: return sid
    body = {"name": SHEET_NAME, "mimeType": "application/vnd.google-apps.spreadsheet", "parents": [ids()["root"]]}
    return drive().files().create(body=body, fields="id").execute(num_retries=4)["id"]

def ensure_tabs(sid, names):
    meta = sheets().spreadsheets().get(spreadsheetId=sid).execute(num_retries=4)
    have = {s["properties"]["title"]: s["properties"]["sheetId"] for s in meta["sheets"]}
    reqs = [{"addSheet": {"properties": {"title": n}}} for n in names if n not in have]
    if reqs: sheets().spreadsheets().batchUpdate(spreadsheetId=sid, body={"requests": reqs}).execute(num_retries=4)
    if "Sheet1" in have and "Sheet1" not in names and len(have) >= 1:
        try: sheets().spreadsheets().batchUpdate(spreadsheetId=sid, body={"requests": [{"deleteSheet": {"sheetId": have["Sheet1"]}}]}).execute(num_retries=4)
        except Exception: pass

def read_tab(sid, tab):
    try: v = sheets().spreadsheets().values().get(spreadsheetId=sid, range=f"'{tab}'").execute(num_retries=4).get("values", [])
    except Exception: return []
    if not v: return []
    hdr = v[0]; return [dict(zip(hdr, r + [""] * (len(hdr) - len(r)))) for r in v[1:]]

def write_tab(sid, tab, header, rows):
    """Replace a tab's contents (values only). Cells are limited to 50,000 characters by Google."""
    clean = lambda x: ("" if x is None else (str(x)[:49000] if not isinstance(x, (int, float)) else x))
    values = [header] + [[clean(r.get(h)) for h in header] for r in rows]
    sheets().spreadsheets().values().clear(spreadsheetId=sid, range=f"'{tab}'").execute(num_retries=4)
    for i in range(0, len(values), 5000):
        sheets().spreadsheets().values().update(spreadsheetId=sid, range=f"'{tab}'!A{i+1}", valueInputOption="RAW",
                                                body={"values": values[i:i+5000]}).execute(num_retries=4)

def set_busy(sid, on):
    """Tells the web page the run is rewriting tabs, so it holds decisions for a few seconds instead of losing them."""
    import datetime
    ensure_tabs(sid, ["Busy"])
    v = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if on else ""
    sheets().spreadsheets().values().update(spreadsheetId=sid, range="'Busy'!A1", valueInputOption="RAW", body={"values": [[v]]}).execute(num_retries=4)

def set_progress(sid, info):
    """Progress of the running audit for the web page's progress box (one JSON cell, tab 'Progress')."""
    import json as _j, datetime
    ensure_tabs(sid, ["Progress"])
    info = dict(info); info["updated"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        sheets().spreadsheets().values().update(spreadsheetId=sid, range="'Progress'!A1", valueInputOption="RAW",
                                                body={"values": [[_j.dumps(info, ensure_ascii=False)]]}).execute(num_retries=2)
    except Exception as e:
        print("progress update failed:", e)


def config(sid=None):
    """Private settings kept in the register sheet (tab Config: key, value) - e.g. source_folder_id, so no folder id is in the code."""
    try: return {r.get("key"): r.get("value") for r in read_tab(sid or spreadsheet_id(), "Config") if r.get("key")}
    except Exception: return {}

def storage():
    """(used_bytes, limit_bytes) of the Google account that holds the data."""
    q = drive().about().get(fields="storageQuota").execute(num_retries=4).get("storageQuota", {})
    return int(q.get("usage") or 0), int(q.get("limit") or 0)

def delete(file_id):
    drive().files().delete(fileId=file_id).execute(num_retries=4)
