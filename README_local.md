# LC Gate Voice-Logger SOP Audit — Howrah division

Transcribes Gateman ↔ Station Master voice-logger clips (Hindi / Bengali / English), checks each call against the SOP in
`config/rules.yaml`, and produces an exception register, per-clip transcripts, a review screen and a daily upload-coverage report.

## Install on any Windows PC
1. Install Python 3.10 or newer from python.org (tick **Add python.exe to PATH**).
2. Copy the `lc_audit` folder to the PC (or unzip the file made by `python make_share_zip.py`).
3. Put `keys.env` (SARVAM_API_KEY, GEMINI_API_KEY) and `credentials.json` in `lc_audit\` or in the folder above it.
4. Double-click **setup.bat**. It creates a private Python environment (`.venv`), installs everything including ffmpeg, and checks the setup.
5. First Google sign-in: `.venv\Scripts\python drive_sync.py --list` opens the browser; sign in with an account that can open the shared
   Drive folder and is listed as a *test user* in the Google Cloud project. The token is saved in `config\token.json` (do not share it).

## Daily use
* **run_daily.bat** — asks for a date or range (Enter = yesterday), pulls those clips from Drive, transcribes, checks SOP, rebuilds `reports\`.
  for this and last month). Can be scheduled in Windows Task Scheduler.
* **review.bat** — opens http://127.0.0.1:5055 to listen to each flagged call and Confirm / Reject.
* `python pipeline.py <folder-or-file>` — process clips already on disk.
* `python coverage.py data\drive_listing.json reports\upload_coverage_2026-11.xlsx 2026 11` — coverage for any month from the Drive listing.
* `python make_share_zip.py` — zip the tool (without data, keys, token) to install on another PC.

## Files
| path | purpose |
|---|---|
| `config/rules.yaml` | the SOP as rules: severity, enabled, item_checks (switch 'line' etc. on/off), confidence threshold |
| `config/gates.csv` | NI LC gate master (from "NI LC details.xlsx"): station → gates |
| `config/channel_map.csv` | logger channel names → LC numbers, e.g. `TKP,GATE6,6` (station,token,lc_no) |
| `config/settings.yaml` | Gemini model list (fallback order), Drive folder id, `process_from` month |
| `identify.py` | station / gate / date from free-form file names; unmatched files are reported as unidentified |
| `pipeline.py` | ffmpeg → Sarvam verbatim → Gemini (audio + transcript → diarized calls) → `evaluate.py` → `data/calls/<id>.json` |
| `evaluate.py` | deterministic SOP checks; every claimed value must appear in that speaker's own words |
| `data/index.json` | which files are done (re-runs skip them); `data/reviews.json` your confirm/reject decisions |

## Costs / limits
* Sarvam: ₹30 per audio hour (₹100 free credit at signup). ~10 h/month → ~₹300/month.
* Gemini free tier: 20 requests/day **per model**; the pipeline uses one request per file and falls back through the models in
  `settings.yaml`. If all are exhausted the file is marked `error: QuotaExhausted` and is picked up on the next run.

## Naming format to request from S&T
`STN_GATE_DDMMYYYY_HHMM.ext`, e.g. `NHT_LC2_04112026_1203.wav`; several gates: `RPH_LC29+30+31_…`. Old styles keep working.
