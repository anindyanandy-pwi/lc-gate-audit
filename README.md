# LC Gate SOP Audit — Howrah Division (private)

Transcribes Station Master ↔ LC Gateman voice-logger clips (Hindi / Bengali / English), checks every call against the SOP
(`config/rules.yaml`), tracks which gates uploaded clips on time (`upload_cutoff_*` in `config/settings.yaml`), and publishes
everything to a Google Sheet + a web page for review.

## How it runs
* **GitHub Actions** (`.github/workflows/daily.yml`) runs `cloud_run.py` every day at 10:17 IST (after the 10:00 upload cutoff).
  It picks up yesterday's clips plus any unprocessed clips of the last 7 days (late uploads), transcribes (Sarvam), analyses (Gemini),
  checks the SOP, and writes results to your Google Drive:
  * `LC Audit Data/` folder — per-recording results, compressed audio, Excel reports + dated snapshots
  * `LC Audit - Register` Google Sheet — Exceptions (with review decisions), Calls, Files, Upload position, Gate x day, Meta
* **Web page** (`apps_script/`) — a Google Apps Script web app bound to that sheet: exceptions with play-from-the-moment audio and
  Confirm / Not a breach buttons (reviewer name + time recorded), upload position, station summary. Works on phone and PC.
* Manual run: Actions → *Daily LC gate audit* → *Run workflow* (optional dates `05-11-2026`, `01-11-2026:05-11-2026`;
  mode `reevaluate` re-checks all stored calls after you change `rules.yaml` — no AI cost).

## Web page
https://script.google.com/macros/s/AKfycbzsN9tjjFTjo7hqQeaUDcDRMgVCwsAzynRtxhjpLUhNGU7oKlGTqGMKHg44OZ97vbsM/exec
(Apps Script project "LC Gate SOP Audit - HWH", bound to the sheet, owned by the office account. To publish code changes:
paste `apps_script/` files into the project, then Deploy → Manage deployments → edit → New version → Deploy; the link stays the same.)
Open it in a browser where only the registered Gmail is signed in (Apps Script does not switch between multiple signed-in accounts).

## Secrets (Settings → Secrets and variables → Actions)
`SARVAM_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_TOKEN` (content of `config/token.json` produced by `python cloud_auth.py`).

## Editable configuration
| file | what |
|---|---|
| `config/rules.yaml` | SOP rules, titles, severity, on/off, which items are required |
| `config/gates.csv` | NI LC gate master (station, LC, AEN, section, active yes/no, aliases) |
| `config/channel_map.csv` | logger channel names → LC numbers |
| `config/settings.yaml` | upload cutoff, Gemini models, start month, backlog days |

The local Windows version (setup.bat / run_daily.bat / review.bat) is described in `README_local.md`.


## Round 2 (10-11-2026): OTP login, review redesign, letter, PDF, rescan, learning
- Web app deployment: **Execute as: Me**, **Who has access: Anyone**. Login is by email code (any email in the Users tab).
- Script property `GITHUB_TOKEN` (fine-grained token, this repo only, Actions read/write) enables the Rescan button.
- After pasting new code run `setup` once from the editor to create tabs and grant permissions.
- Upload cutoff: on or before 07:00 hrs on D+1. Runs 07:05, 11:00, 14:00, 17:00, 19:05 IST.
- Spec: docs/ROUND2_SPEC.md
