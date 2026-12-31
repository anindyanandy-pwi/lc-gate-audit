"""Checks a PC is ready: Python packages, ffmpeg, API keys, Google credentials and sign-in."""
import pathlib, sys, os
HERE = pathlib.Path(__file__).resolve().parent; ok = True
def say(good, msg): 
    global ok; ok &= good; print(("  OK   " if good else "  MISSING ") + msg)
print("LC Gate SOP audit - setup check")
try:
    import requests, yaml, openpyxl, flask, googleapiclient, google_auth_oauthlib; say(True, "Python packages")
except Exception as e: say(False, f"Python packages ({e}) - run setup.bat")
try:
    from common import FFMPEG; say(True, f"ffmpeg ({FFMPEG})")
except SystemExit as e: say(False, str(e))
keys = next((p for p in [HERE / "keys.env", HERE.parent / "keys.env"] if p.exists()), None)
txt = keys.read_text() if keys else ""
say("SARVAM_API_KEY=" in txt, "SARVAM_API_KEY in keys.env (put keys.env in this folder or the folder above)")
say("GEMINI_API_KEY=" in txt, "GEMINI_API_KEY in keys.env")
cred = next((p for p in [HERE / "config" / "credentials.json", HERE.parent / "credentials.json"] if p.exists()), None)
say(bool(cred), "credentials.json (Google OAuth desktop client) in config\\ or the folder above")
say((HERE / "config" / "token.json").exists(), "Google sign-in done (config\\token.json) - if missing, run: .venv\\Scripts\\python drive_sync.py --list")
say((HERE / "config" / "gates.csv").exists(), "gate master config\\gates.csv")
print("\nReady." if ok else "\nFix the MISSING items above, then run setup.bat again.")
