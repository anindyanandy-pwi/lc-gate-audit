"""Trial of a proposed SOP (portal "SOP approvals"): re-checks the last 7 days' stored calls with the SOP in force and with the
proposal, and writes the difference to the "SopTrial" tab for the super-admin. Free: no AI, only the stored transcripts.
Usage: python sop_trial.py <proposal id>"""
import sys, json, datetime, copy, collections
from common import RULES
import gstore
from cloud_run import load_sop, IST
from evaluate import evaluate_file, SOP2_DEFAULT, SOP3_DEFAULT

TITLE = {r["id"]: r["title"] for r in RULES["rules"]}


def main(pid):
    sid = gstore.spreadsheet_id(); I = gstore.ids()
    gstore.ensure_tabs(sid, ["SopTrial"])
    rows = gstore.read_tab(sid, "SOP")
    prop = next((r for r in rows if str(r.get("id")) == str(pid)), None)
    if not prop: sys.exit(f"proposal {pid} not found")
    st = json.loads(prop.get("settings") or "{}"); ver = int(st.get("version") or 3)
    base = SOP3_DEFAULT if ver == 3 else SOP2_DEFAULT
    new = {**base, **st, "items": {**base["items"], **(st.get("items") or {})}, "version": ver}
    table = load_sop(rows)                                    # approved versions only

    def current(day):
        cur = None
        for x in table:
            if x["effective_from"] <= day: cur = x
        return cur

    today = datetime.datetime.now(IST).date(); since = str(today - datetime.timedelta(days=7))
    want = {r["file_id"] for r in gstore.read_tab(sid, "Files") if str(r.get("date") or "") >= since and r.get("file_id")}
    files = {n: m for n, m in gstore.list_names(I["calls"]).items() if n.rsplit(".", 1)[0] in want}
    before = collections.Counter(); after = collections.Counter(); calls = 0
    for n, meta in files.items():
        d = json.loads(gstore.get_bytes(meta["id"]).decode("utf-8")); calls += len(d.get("calls") or [])
        a = evaluate_file(copy.deepcopy(d), current(str(d.get("date"))[:10]))
        b = evaluate_file(copy.deepcopy(d), new)
        for doc, cnt in ((a, before), (b, after)):
            for c in doc.get("calls", []):
                for f in c.get("findings", []):
                    if f["status"] in ("breach", "needs_listening"): cnt[TITLE.get(f["rule_id"], f["rule_id"])] += 1
    res = {"from": since, "to": str(today), "recordings": len(files), "calls": calls,
           "before": sum(before.values()), "after": sum(after.values()),
           "rules": sorted([[k, before.get(k, 0), after.get(k, 0)] for k in set(before) | set(after)], key=lambda r: -max(r[1], r[2]))}
    old = [r for r in gstore.read_tab(sid, "SopTrial") if str(r.get("id")) != str(pid)]
    old.append({"id": str(pid), "at": f"{datetime.datetime.now(IST):%d-%m-%Y %H:%M}", "result": json.dumps(res, ensure_ascii=False)})
    gstore.write_tab(sid, "SopTrial", ["id", "at", "result"], old)
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")
