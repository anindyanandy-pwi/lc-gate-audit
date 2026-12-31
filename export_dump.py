"""One-off: copy every tab of the register sheet into dump.json (for statistics / showcase). No AI use."""
import json, gstore
sid = gstore.spreadsheet_id()
meta = gstore.sheets().spreadsheets().get(spreadsheetId=sid).execute(num_retries=4)
out = {}
for s in meta["sheets"]:
    t = s["properties"]["title"]
    v = gstore.sheets().spreadsheets().values().get(spreadsheetId=sid, range=f"'{t}'").execute(num_retries=4).get("values", [])
    out[t] = v; print(t, len(v))
json.dump(out, open("dump.json", "w"), ensure_ascii=False)

# Gemini token use of each clip processed since 18-11-2026 (for the real cost per clip)
hdr = out.get("Files", [[]])[0]; rows = [dict(zip(hdr, r + [""] * (len(hdr) - len(r)))) for r in out.get("Files", [])[1:]]
names = gstore.list_names(gstore.ids()["calls"])
use = {}
for r in rows:
    if (r.get("processed_at") or "") >= "2026-11-18" and (r["file_id"] + ".json") in names:
        try:
            d = json.loads(gstore.get_bytes(names[r["file_id"] + ".json"]["id"]))
            use[r["file_id"]] = {"usage": d.get("usage"), "model": d.get("model"), "tier": d.get("tier"), "duration_s": r.get("duration_s")}
        except Exception as e: print("skip", r["file_id"], e)
json.dump({"tabs": out, "usage": use}, open("dump.json", "w"), ensure_ascii=False)
print("usage rows", len(use))
# kept in the private data folder on Drive (a GitHub artifact would be downloadable by anyone once the repository is public)
import datetime, pathlib
name = f"register-dump-{datetime.datetime.now():%Y%m%d-%H%M}.json"
gstore.put_file(gstore.ids()["reports"], name, "dump.json", "application/json"); pathlib.Path("dump.json").unlink()
print("saved to Drive: LC Audit Data/reports/" + name)
