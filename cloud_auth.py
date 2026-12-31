"""One-time Google sign-in for the cloud run. Produces config/token.json with the scopes the cloud run needs
(read the shared clips folder + create/update its own results folder and sheet). Paste the file's content into the
GitHub secret GOOGLE_TOKEN.   Usage on a PC with a browser:  python cloud_auth.py
Without a local browser (manual):                          python cloud_auth.py --manual"""
import sys, json, pathlib, os
from google_auth_oauthlib.flow import InstalledAppFlow, Flow
from gstore import SCOPES, HERE
cred = next((p for p in [HERE / "config" / "credentials.json", HERE.parent / "credentials.json", HERE / "credentials.json"] if p.exists()), None)
if not cred: sys.exit("credentials.json not found (config/ or the folder above)")
out = HERE / "config" / "token.json"
if "--manual" in sys.argv:
    os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"
    flow = Flow.from_client_secrets_file(str(cred), scopes=SCOPES, redirect_uri="http://localhost:8765/")
    url, _ = flow.authorization_url(access_type="offline", prompt="consent")
    print("Open this link, sign in, then paste the full address of the 'site can't be reached' page here:\n" + url)
    flow.fetch_token(authorization_response=input("> ").strip()); creds = flow.credentials
else:
    creds = InstalledAppFlow.from_client_secrets_file(str(cred), SCOPES).run_local_server(port=0, access_type="offline", prompt="consent")
out.write_text(creds.to_json()); print(f"saved {out}. Put its whole content into the GitHub secret GOOGLE_TOKEN.")
