"""Tiny check that Gemini Flex works for our model (a few tokens, well under Rs 1). Run with: python flex_check.py"""
import os, time, json, requests, yaml
m = yaml.safe_load(open("config/settings.yaml"))["gemini_models"][0]
for tier in ("standard", "flex", "flex", "flex", "flex", "flex", "flex"):
    if tier == "flex": time.sleep(30)
    body = {"contents": [{"parts": [{"text": "Reply with the single word OK."}]}], "generationConfig": {"maxOutputTokens": 20, "thinkingConfig": {"thinkingLevel": "low"}}}
    if tier == "flex": body["service_tier"] = "flex"
    t = time.time()
    r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent",
                      headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]}, json=body, timeout=600)
    j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    print(f"[{tier}] HTTP {r.status_code} in {time.time() - t:.1f}s model={j.get('modelVersion')} keys={list(j)}")
    print(f"[{tier}] usage={json.dumps(j.get('usageMetadata', {}))}")
    print(f"[{tier}] tier headers={ {k: v for k, v in r.headers.items() if 'tier' in k.lower() or 'service' in k.lower()} }")
    if r.status_code != 200: print(f"[{tier}] body={r.text[:300].replace(chr(10),' ')}")
