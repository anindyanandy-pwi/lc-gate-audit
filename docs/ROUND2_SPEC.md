# LC Audit web page – Round 2 spec (agreed 10-11-2026)

## Login – email OTP
- Any email (not only Gmail). User types registered email → 6-digit code mailed from office Gmail (script owner).
- Code valid 5 min, max 5 wrong tries. Session 15 days. Logout button.
- Web app redeployed: Execute as **Me**, access **Anyone**. Fixes multi-account browser error.
- Reviewers' Editor/Viewer access to Sheet + data folder removed; only admin (jayantinandy@gmail.com) keeps it. Decisions change only via page (lock + reason + History).
- Fix: LockService.getScriptLock() (getDocumentLock is null in web app).

## Layout
- PC primary: two-pane (list left with filters, pending first; call right). Phone: stacked, one call, Next button.
- Card: header (date, station, LC, train, call type), audio + transcript at top (tap line = play from there), SM-vs-Gateman checklist.
- **Every item judged separately**: each ✗ row has Confirm / Not a breach / Listen later + reason. Next enabled when all items decided.
- "Not a breach" reasons: Tool misheard; Local train name; No train passed / cancelled; Wrong gate / call; Acceptable practice; Other (+ free text).
- Audio-unclear clips clearly marked (badge); reviewer must confirm "Audio unclear" or "Audio is OK" (OK → queued for re-transcribe).
- Calm colours: red only on badge and ✗. Reviewed calls collapse to grey line. Keys on PC: C/N/Space/J.
- Home tab: pending reviews, yesterday upload position, worst 5 gates (confirmed breaches, month), pending count per reviewer **by name**.

## Learning from false flags
- Pattern = same rule + same gate/station + same reason. Suggested after **5 rejections from any reviewers**.
- **Admin only** approves/rejects. Approved fixes recorded (who/when), can be switched off.
- Auto-cleared flags stay visible, greyed, "Auto-cleared (learned fix #n)"; random sample re-shown to reviewers.
- Admin: Suggestions, Learned fixes, Rule strictness (% rejected per rule).
- No feeding past rejections to the AI as examples.

## Daily letter – on demand, no scheduling, everyone can generate
- One day per letter. Letter date and "position as on" = generation date/time. Default reported day = recordings whose cutoff has passed (e.g. generated 10-11 → recordings of 09-11, due 10:00 on 10-11); user may pick another date. Confirmed: letter is issued ~20:00–21:00 after evening review, so default = previous day's recordings. Before generating, page offers "Fetch new clips" so late uploads (after the 10:17 run) are counted/checked. Proposed extra section: late uploads for earlier days received since the last letter. Output: **Word (.docx)** only, downloaded from the page; copy saved to Drive with who/when.
- To: Sr DSTE/Co/HWH. Subject: Uploading of LC gate voice-logger recordings – position for dd-mm-yyyy. Letter date = generation date. No reference number. English.
- Content: cutoff line; table of all active gates with clip count **by cutoff** and **after cutoff** (0 included); station-level line for clips whose gate can't be identified; list of **reviewer-confirmed** audio-unclear clips.
- NOT in letter: SOP breaches (those go in exception report).
- Signature: Engg/CNL/HWH. Copy to: PS to DRM/HWH for kind information of DRM/HWH.
- User will refine formatting later.

## Exception report – PDF, downloaded from the page
- Uses current filters. Header: period, filters, cutoff rule, generated at/by. Per call blocks with each item: what SM said / GM repeated, decision, reviewer name+designation, time, reason, override history. Summary page by station and rule. Copy saved to Drive.

## Rescan button (GitHub workflow_dispatch from page)
- Modes: Fetch new clips (all users); Recheck with current rules (admin); Full re-transcribe (admin, uses Gemini credit).
- Shows running/done. Existing decisions kept; dropped flags marked "Withdrawn by recheck", never deleted.
- Needs fine-grained GitHub token (this repo, Actions write) – user creates and pastes into Script Properties.

## Other
- Gemini billing on (user, 10-11 night): 3.5 Flash main, fallbacks kept as backup.
- Not doing: email digest, repeat-gate watch.

## Build order (deploy + user check after each)
1. Lock fix + OTP login  2. New layout + per-item reasons + audio-unclear  3. Exception PDF + daily letter  4. Rescan button  5. Learning from false flags

## Cutoff and schedule (confirmed 10-11-2026, supersedes earlier timing notes)
- Reading A: recordings of day D due by **19:00 on D+1** (settings: upload_cutoff_days_after 1, upload_cutoff_time "19:00").
- Auto runs daily at 11:00, 14:00, 17:00, 19:05 IST; each processes only new clips. Clips after 19:00 still processed, counted as late.
- Evening review; letter generated ~20:30 on D+1, dated that day, "position as on <time>", covering recordings of D.
- Letter keeps the optional section for late uploads of earlier days (decision pending from user).

## Cutoff correction (10-11-2026, supersedes the 19:00 note above)
- Recordings of D due **on or before 07:00 on D+1** (07:00:59 counts as on time).
- Runs: 07:05 (added, just after cutoff), 11:00, 14:00, 17:00, 19:05 IST.
- Letter at ~20:30 on D+1 covers recordings of D, plus section "Late uploads for earlier days received since the last letter" (confirmed: include).

## 12-11-2026 changes
- Review grouped per recording: call strip, per-item "missed in n of N calls" pattern, items still judged separately.
- LC always from file name / channel map; spoken gate name kept in gate_spoken. RPHNORTH/RPHSOUTH -> RPH.
- Home shows AI status (limit reached / clips waiting / up to date) and warns if no run for 5 h. Free limit resets ~13:30 IST.
- Automatic runs now started by Apps Script timers (installSchedule: 07:05, 11:00, 14:00, 17:00, 19:05 IST); GitHub cron removed (it delayed runs by hours).
- Open: user says 45 gates, list has 47 (candidates 32C AMBG, 32/1/C GNJP, 4C MUG) - to be decided by user later.

## Round 3 (built, live as web app V9 on 12-11-2026)
- Review labels: "Decisions for Call X of N (...)" heading in an outlined box, each item tagged "Call X · item i of n", pattern table marked "for information only", Next button names the next call.
- Progress box: run writes progress to sheet per clip; page polls every 15 s; steps (Drive -> listening n of N with current file -> updating register -> done/stopped at AI limit); button greyed while a run is going, shows who started it.
- Stop button on the progress box (cancels the running GitHub run; clips already done are kept, the rest wait for the next run).
- Buttons: everyone sees only "Check for new clips now" (normal run). Admin-only folded "Admin tools": "Re-apply the rules (no AI cost)" and "Re-listen to one day's clips (uses AI credit)" with date picker + confirmation showing clip count.

## Train name not mandatory (decision 12-11-2026)
- item_checks.train_name = observation: train name no longer counts in A1/A2/C1/C2. New rule N1 notes a missed train name as an observation only (not a breach, not in letter/PDF).
- Checklist row shows "Train name (not counted)" in amber instead of red.
- SOP texts on screen now read "train number and direction (UP/DN)".
- After re-applying the rules, items whose only miss was train name become "withdrawn" (accepted, including already-confirmed ones). Letters already issued are unchanged.

## Reviewer corrections of the transcript (12-11-2026)
- Every reviewer can: change the speaker of any single line (SM / Gateman dropdown on each line), swap SM and Gateman for a whole call, change the call type (advice / closure / opening / other).
- Saved in the "Corrections" tab (who, when, from -> to) and in History (rule = CORRECTION).
- Each correction immediately starts a re-check of that recording only (mode reevaluate, file_id input; no AI cost). Items that no longer apply become withdrawn; decisions on unchanged items are kept.
- Corrections are re-applied on every later run, including a re-listen (lines matched by number and time). The AI's original label is kept and shown as "tool said ...".

## Corrections grouped into one re-check (decision 12-11-2026)
- A correction only saves a row (Corrections tab, with at_iso). No run per correction.
- One run takes every recording with waiting corrections, started by: the "Apply corrections & re-check now" button (anyone); automatically after 20 minutes with no review activity by anyone (decisions, corrections, opening a recording), checked every 5 minutes, max 7 automatic runs a day; and every scheduled or manual "Check for new clips" run takes waiting corrections along. If a scheduled check is due within 30 minutes the automatic start waits for it.
- Items of a corrected call are on hold (greyed, buttons and keys disabled, refused by the server) until the call's re-check (Calls.checked_at newer than the correction).

## New SOP, audio categories, one-page letter, unmatched files (decisions 18/19-11-2026)
- SOP version 2, in force from a date saved in Admin → SOP (SOP tab: effective_from, settings, reason, who). Admin or users ticked "Can edit SOP".
  - Information call: SM gives train number (not for goods / non-scheduled), line (UP/DN or line name), time. Gateman: only the private-number exchange.
  - Confirmation call: Gateman gives train number, line, time. SM: private numbers are enough.
  - Every call (opening and other too): private numbers given by both and repeated back exactly; a different-digit repeat (64 for 46) is a breach.
  - Dropped: train name, "no confirmation call found". Time counts only when clearly a clock time (h:mm, baje/টা/o'clock, "time 8 26").
  - Each item Required / Noted only / Not required. Rules S1–S5 in config/rules.yaml; evaluate.evaluate_v2.
  - On save: all stored recordings re-checked (no AI cost); every item still pending from before the date is withdrawn. Recordings from the date heard with the old instructions can be listened to again (count and cost shown first).
  - AI now also notes who said the time, the train kind (goods etc.) and what number was said back for each private number (listen_v 2).
  - Reviewers can set the train type (scheduled / goods) per call.
- Audio check: Empty / incomplete, Unclear, Audio OK (recheck), with the tool's first guess. Letter lists empty/incomplete and unclear on separate rows.
- Letter on one page: one table (not uploaded, late, empty/incomplete, unclear, gate not identifiable), late uploads of earlier days as one line.
- Dates written with month names are read (2ND NOV, 17 Nov, nov17, 17-Nov-2026). Files with no date or gate are listed (Unmatched tab, last 45 days) and shown as "Needs manual check"; reviewers give the date / gate in Review; saved as a correction (kind assign), applied by the next run, counted in the letter.
- Review tab count = recordings waiting. Tool renamed "NI LC Voice Logger Monitoring System, HWH".

## Round: trilingual portal (19-11-2026)
- Language selector (English / हिन्दी / বাংলা) at the top of every page, also on the login page; the choice is remembered on that device.
- Translation is done in the page itself from a phrase list (~570 phrases): every on-screen label, button, message, rule title and server message in the list is shown in the chosen language; numbers and dates are kept. Names, stations, file names and transcripts stay as they are.
- The reason chosen for "Not a breach" is stored in English whatever the screen language (data-r attribute), so the sheet and the letter are unaffected.
- The letter, PDF and Excel registers stay in English (official documents).

## Round: Gemini Flex tier (20-11-2026)
- settings.yaml `gemini_tier: flex`: each clip is first sent on Google's Flex tier (same model, half price, lower priority).
- Busy (503/429), refused, or no answer within `flex_wait_seconds` (240 s) -> the same request goes at once on the normal tier; no clip is lost.
- After `flex_give_up_after` (2) Flex misses in one run, the rest of that run uses the normal tier.
- The model column of the Files tab shows "(flex)" for clips answered on Flex.
- Check on 20-11-2026 (mode flex-check): Flex accepted (X-Gemini-Service-Tier: flex) but 7/7 tries got 503 "high demand". Requests to gemini-3.5-flash are served by gemini-3.6-flash.

## Round: lower GitHub Actions use (02-12-2026)
- November: GitHub's free 2,000 min/month ($12) is shared by all the account's private repos; gps-crosscheck ($6.73) + lc-gate-audit ($5.14) + others ($1.49) used it up on 29-11.
- Clips are listened to 3 at a time (settings.yaml `parallel_clips`); each clip mostly waits on Sarvam / Gemini. Google clients are per thread; the local index and temp files are thread-safe; Sarvam-credit / Gemini-quota stops still stop the run.
- Automatic runs: the 07:05 run always goes. The 11:00 / 14:00 / 17:00 / 19:05 runs start only when an audio/video file was added to Drive since the last run (own mp3 copies ignored), a correction is waiting, or clips are held by an AI limit. A skipped slot is recorded (AUTO_CHECKED_AT) and counts as a check for the Home "did not run" warning.
