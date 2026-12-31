import json,sys,glob
for f in sys.argv[1:] or glob.glob("data/calls/*.json"):
    d=json.load(open(f,encoding="utf-8")); print("\n####",d["src"].split("/")[-1],d["station"],d["gates"],d["date"],d["duration"],"s",d["language"],d["quality"],"model",d.get("model"),"|",d["file_notes"])
    for c in d["calls"]:
        print(f"  {c['call_id']} {c['start']}-{c['end']} type={c['type']} gate={c.get('gate_mentioned')} verdict={c.get('verdict')}  :: {c.get('summary')}")
        for u in c["utterances"]: print(f"     [{u['t']}] {u['speaker']}: {u['text']}  ({u['en']})")
        for fnd in c.get("findings") or []:
            if fnd["status"]!="ok": print(f"     -> {fnd['rule_id']} {fnd['status']} ({fnd['confidence']}) @{fnd['t']}: {fnd['note']}")
