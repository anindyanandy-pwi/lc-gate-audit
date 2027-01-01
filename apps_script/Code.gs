/**
 * LC Gate SOP Audit - web page (Google Apps Script, bound to the "LC Audit - Register" sheet).
 * Deploy: Deploy > Manage deployments > edit > New version.  Execute as: Me.  Who has access: Anyone.
 * Login: email one-time code (OTP). Only emails listed and active in the "Users" tab can log in. A login lasts 15 days.
 * The page reads and writes the sheet itself, so officials need no access to the sheet or Drive.
 * Decisions lock on first Confirm / Not a breach; any later change is an override that needs a written reason (logged in "History").
 * Script properties: GITHUB_TOKEN (fine-grained token, Actions read/write on the repo) for the Rescan button.
 */
var SHEET_ID = '1ybVCspdt1VaPuHj6fD4mJAqHL7TVGh6iEQxHXwSMwTg';   // LC Audit - Register
var REPO = 'anindyanandy-pwi/lc-gate-audit', WORKFLOW = 'daily.yml';
var USERS = 'Users', HISTORY = 'History', LEARNED = 'Learned', LETTERS = 'Letters', RUNS = 'Runs';
var USER_HDR = ['email', 'name', 'designation', 'role', 'active', 'added_by', 'added_at'];
var HIST_HDR = ['at', 'key', 'date', 'station', 'lc', 'rule', 'from', 'to', 'by_name', 'by_designation', 'by_email', 'reason_or_note', 'reason_cat'];
var LEARN_HDR = ['id', 'rule_id', 'rule_title', 'station', 'lc', 'reason_cat', 'count', 'status', 'by_name', 'at', 'note'];
var LETTER_HDR = ['generated_at', 'generated_iso', 'recording_date', 'by_name', 'by_designation', 'by_email', 'file_name', 'file_id'];
var RUN_HDR = ['at', 'mode', 'dates', 'by_name', 'by_designation', 'by_email', 'result'];
var FINAL = { confirmed: 1, rejected: 1 };
var REASONS = ['Tool misheard', 'Local train name', 'No train passed / cancelled', 'Wrong gate / call', 'Acceptable practice', 'Other'];
var SESSION_DAYS = 15, OTP_MIN = 5, OTP_TRIES = 5, SUGGEST_AT = 5;
/* Super-admin (decision 31-12-2026): written here, not in the Users tab, so nobody can add, change or remove it from the page or the sheet.
   Only the super-admin adds or changes users, sees Settings (login log, active logins, users, SOP approvals, system settings) and approves SOP changes.
   Other Admins are soft admins: review, overrides, rescans, letters, and SOP proposals that wait for the super-admin. */
var SUPER = 'jayantinandy@gmail.com';
var LOGINLOG = 'LoginLog', LOGIN_HDR = ['at', 'event', 'email', 'name', 'detail', 'device'];

function doGet() {
  return HtmlService.createTemplateFromFile('Index').evaluate()
    .setTitle('NI LC Voice Logger Monitoring System, HWH')
    .addMetaTag('viewport', 'width=device-width, initial-scale=1')
    .setXFrameOptionsMode(HtmlService.XFrameOptionsMode.ALLOWALL);
}

// ---------------- helpers ----------------
function ss_() { return SpreadsheetApp.openById(SHEET_ID); }
function sheet_(name) { return ss_().getSheetByName(name); }
function now_() { return Utilities.formatDate(new Date(), 'Asia/Kolkata', 'dd-MM-yyyy HH:mm'); }
function fmt_(d, f) { return Utilities.formatDate(d, 'Asia/Kolkata', f); }
function props_() { return PropertiesService.getScriptProperties(); }
function tab_(name, hdr) {
  var sh = sheet_(name) || ss_().insertSheet(name);
  if (sh.getLastRow() === 0) sh.appendRow(hdr);
  return sh;
}
function rows_(name) {
  var sh = sheet_(name); if (!sh || sh.getLastRow() < 2) return [];
  var v = sh.getDataRange().getDisplayValues(), h = v[0], out = [];
  for (var i = 1; i < v.length; i++) { var o = {}; for (var j = 0; j < h.length; j++) o[h[j]] = v[i][j]; out.push(o); }
  return out;
}
function meta_() { var m = {}; rows_('Meta').forEach(function (r) { m[r.key] = r.value; }); return m; }
function hash_(s) { return Utilities.base64EncodeWebSafe(Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, s)); }
function md5mod10_(s) {   // same as python int(md5(s).hexdigest(), 16) % 10
  var b = Utilities.computeDigest(Utilities.DigestAlgorithm.MD5, s, Utilities.Charset.UTF_8), r = 0;
  for (var i = 0; i < b.length; i++) { var x = (b[i] + 256) % 256; r = (r * 16 + (x >> 4)) % 10; r = (r * 16 + (x & 15)) % 10; }
  return r;
}
function isoDay_(s) {   // dd-mm-yyyy or yyyy-mm-dd -> yyyy-mm-dd
  s = String(s || '').trim(); var m = s.match(/^(\d{2})-(\d{2})-(\d{4})$/);
  return m ? m[3] + '-' + m[2] + '-' + m[1] : s;
}
function dmy_(iso) { var p = String(iso || '').split('-'); return p.length === 3 && p[0].length === 4 ? p[2] + '-' + p[1] + '-' + p[0] : iso; }
function colMap_(sh) {   // header -> 1-based column, creating missing columns on demand
  var h = sh.getRange(1, 1, 1, Math.max(1, sh.getLastColumn())).getValues()[0];
  return function (n) { var i = h.indexOf(n); if (i < 0) { sh.getRange(1, h.length + 1).setValue(n); h.push(n); i = h.length - 1; } return i + 1; };
}
/** The daily run rewrites tabs for a few seconds; wait instead of losing a decision. */
function waitBusy_() {
  var sh = sheet_('Busy'); if (!sh) return;
  for (var k = 0; k < 10; k++) {
    var v = String(sh.getRange('A1').getValue() || '');
    if (!v) return;
    var t = new Date(v); if (isNaN(t) || (new Date() - t) > 10 * 60 * 1000) return;   // stale flag
    Utilities.sleep(3000);
  }
  throw new Error('The automatic run is updating the register right now. Please try again in a minute.');
}

// ---------------- login: email one-time code ----------------
function dev_(ua) {   // short device text from the browser's user agent
  ua = String(ua || ''); if (!ua) return '';
  var os = /Android/i.test(ua) ? 'Android phone' : /iPhone|iPad/i.test(ua) ? 'iPhone/iPad' : /Windows/i.test(ua) ? 'Windows PC' : /Mac OS/i.test(ua) ? 'Mac' : /Linux/i.test(ua) ? 'Linux PC' : 'other';
  var br = /Edg\//.test(ua) ? 'Edge' : /OPR\//.test(ua) ? 'Opera' : /SamsungBrowser/.test(ua) ? 'Samsung browser' : /Chrome\//.test(ua) ? 'Chrome' : /Firefox\//.test(ua) ? 'Firefox' : /Safari\//.test(ua) ? 'Safari' : 'browser';
  return os + ', ' + br;
}
function logLogin_(event, email, name, detail, ua) {
  try { tab_(LOGINLOG, LOGIN_HDR).appendRow([now_(), event, String(email || ''), String(name || ''), String(detail || ''), dev_(ua)]); } catch (e) {}
}
function findUser_(email) {
  email = String(email || '').trim().toLowerCase();
  var u = rows_(USERS).filter(function (r) { return String(r.email).trim().toLowerCase() === email && String(r.active).toLowerCase() !== 'no'; })[0];
  if (email === SUPER) return { email: email, name: (u && u.name) || 'Anindya Nandy', designation: (u && u.designation) || 'SSE/P.Way/Planning', role: 'Admin', super: true, can_edit_sop: true };
  return u ? { email: email, name: u.name, designation: u.designation, role: (u.role === 'Admin' ? 'Admin' : 'Reviewer'), super: false,
               can_edit_sop: true } : null;   // every reviewer may propose an SOP change; only the super-admin's approval brings it into force
}

function requestCode(email, ua) {
  email = String(email || '').trim().toLowerCase();
  if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) throw new Error('Enter a valid email address.');
  var u = findUser_(email);
  if (!u) { logLogin_('not registered', email, '', 'asked for a login code', ua); throw new Error('This email is not registered. Please ask the administrator to add you.'); }
  var cache = CacheService.getScriptCache();
  if (cache.get('otpsent:' + email)) throw new Error('A code was sent less than a minute ago. Please check your inbox (and spam folder).');
  if (MailApp.getRemainingDailyQuota() < 1) throw new Error('Daily email limit reached. Please try again tomorrow or ask the administrator.');
  var code = String(Math.floor(100000 + Math.random() * 900000));
  cache.put('otp:' + email, JSON.stringify({ h: hash_(email + ':' + code), tries: 0 }), OTP_MIN * 60);
  cache.put('otpsent:' + email, '1', 60);
  MailApp.sendEmail({
    to: email, name: 'NI LC Voice Logger Monitoring System, HWH', subject: 'NI LC Voice Logger login code: ' + code,
    body: 'Dear ' + u.name + ',\n\nYour login code for the NI LC Voice Logger Monitoring System is: ' + code + '\n\nIt is valid for ' + OTP_MIN +
      ' minutes. If you did not ask for it, ignore this email.\n\n- NI LC Voice Logger Monitoring System, HWH'
  });
  logLogin_('code sent', email, u.name, '', ua);
  return { ok: true, minutes: OTP_MIN };
}

function verifyCode(email, code, ua) {
  email = String(email || '').trim().toLowerCase(); code = String(code || '').replace(/\D/g, '');
  var cache = CacheService.getScriptCache(), raw = cache.get('otp:' + email);
  if (!raw) { logLogin_('code expired', email, '', 'code expired or never sent', ua); throw new Error('The code has expired or was never sent. Please ask for a new code.'); }
  var o = JSON.parse(raw);
  if (o.h !== hash_(email + ':' + code)) {
    o.tries++;
    if (o.tries >= OTP_TRIES) { cache.remove('otp:' + email); logLogin_('too many wrong codes', email, '', OTP_TRIES + ' wrong codes', ua); throw new Error('Too many wrong codes. Please ask for a new code.'); }
    cache.put('otp:' + email, JSON.stringify(o), OTP_MIN * 60);
    logLogin_('wrong code', email, '', 'attempt ' + o.tries + ' of ' + OTP_TRIES, ua);
    throw new Error('Wrong code. ' + (OTP_TRIES - o.tries) + ' attempt(s) left.');
  }
  cache.remove('otp:' + email);
  var u = findUser_(email); if (!u) { logLogin_('not registered', email, '', 'correct code but no longer registered', ua); throw new Error('This email is not registered.'); }
  var token = Utilities.getUuid() + Utilities.getUuid(), exp = Date.now() + SESSION_DAYS * 86400000;
  props_().setProperty('S_' + hash_(token), JSON.stringify({ email: email, exp: exp, at: now_(), dev: dev_(ua) }));
  cleanSessions_();
  logLogin_('logged in', email, u.name, 'login valid ' + SESSION_DAYS + ' days', ua);
  return { token: token, exp: exp };
}

function logout(token, ua) {
  if (token) {
    var raw = props_().getProperty('S_' + hash_(token));
    if (raw) { try { var s = JSON.parse(raw), u = findUser_(s.email); logLogin_('logged out', s.email, u ? u.name : '', '', ua); } catch (e) {} }
    props_().deleteProperty('S_' + hash_(token));
  }
  return { ok: true };
}

function cleanSessions_() {
  var p = props_().getProperties(), now = Date.now();
  Object.keys(p).forEach(function (k) {
    if (k.indexOf('S_') !== 0) return;
    try { if (JSON.parse(p[k]).exp < now) props_().deleteProperty(k); } catch (e) { props_().deleteProperty(k); }
  });
}

/** The logged-in official (throws if not logged in / not registered). */
function need_(token, admin) {
  var raw = token ? props_().getProperty('S_' + hash_(token)) : null;
  if (!raw) throw new Error('LOGIN: Please log in.');
  var s = JSON.parse(raw);
  if (s.exp < Date.now()) { props_().deleteProperty('S_' + hash_(token)); logLogin_('login expired', s.email, '', 'after ' + SESSION_DAYS + ' days', ''); throw new Error('LOGIN: Your login has expired. Please log in again.'); }
  var u = findUser_(s.email);
  if (!u) throw new Error('LOGIN: Your email is no longer registered.');
  if (admin === 'super' && !u.super) throw new Error('Only the super-admin can do this.');
  if (admin && u.role !== 'Admin') throw new Error('Only an administrator can do this.');
  return u;
}

// ---------------- data for the page ----------------
function getDashboard(token) {
  var u = need_(token), m = meta_();
  var cut = new Date(); cut.setDate(cut.getDate() - 75); var cutIso = fmt_(cut, 'yyyy-MM-dd'), rf = reviewFrom_();
  var ex = rows_('Exceptions').filter(function (r) {
    return r.date >= rf && (r.date >= cutIso || !r.decision || r.decision === 'listen');
  }).map(function (r) {
    return { key: r.key, date: r.date, station: r.station, lc: r.lc, train: r.train, call_type: r.call_type, call_start: r.call_start,
      call_end: r.call_end, rule_id: r.rule_id, rule_title: r.rule_title, detail: r.detail, sop: r.sop, status: r.status,
      flag_time: r.flag_time, file_id: r.file_id, call_id: r.call_id, recording: r.recording, summary: r.summary,
      decision: r.decision, reviewer: r.reviewer, reviewer_designation: r.reviewer_designation, reviewed_at: r.reviewed_at,
      review_note: r.review_note, override_count: r.override_count, override_reason: r.override_reason, reason_cat: r.reason_cat,
      auto_fix: r.auto_fix, sample_check: r.sample_check, withdrawn_at: r.withdrawn_at };
  });
  var files = rows_('Files').filter(function (r) { return r.date >= rf && (r.date >= cutIso || r.audio_flag === 'unclear'); }).map(function (r) {
    return { file_id: r.file_id, date: r.date, station: r.station, gates: r.gates, recording: r.recording, uploaded_at: r.uploaded_at,
      duration_s: r.duration_s, calls: r.calls, quality: r.quality, audio_flag: r.audio_flag, audio_guess: r.audio_guess, audio_decision: r.audio_decision, drive_id: r.drive_id,
      audio_reviewer: r.audio_reviewer, audio_designation: r.audio_designation, audio_reviewed_at: r.audio_reviewed_at };
  });
  var chk = {}, callRows = rows_('Calls');
  callRows.forEach(function (r) { chk[r.file_id + '|' + r.call_id] = r.checked_at || ''; });
  var corrPending = {};   // calls corrected after their last check: their items are greyed until the re-check
  rows_(CORR).forEach(function (r) { var k = r.file_id + '|' + r.call_id; if ((r.at_iso || '9') > (chk[k] || '')) corrPending[k] = r.by_name; });
  var calls = callRows.filter(function (r) { return r.date >= cutIso; }).map(function (r) {
    return { file_id: r.file_id, call_id: r.call_id, date: r.date, station: r.station, lc: r.lc, verdict: r.verdict, type: r.type, start: r.start, end: r.end, train: r.train };
  });
  // reviewer activity (today / last 7 days) from the History log
  var today = fmt_(new Date(), 'dd-MM-yyyy'), wk = new Date(); wk.setDate(wk.getDate() - 7);
  var act = {};
  rows_(HISTORY).forEach(function (h) {
    var p = String(h.at).split(' ')[0].split('-'); if (p.length !== 3) return;
    var d = new Date(+p[2], +p[1] - 1, +p[0]); if (d < wk) return;
    var k = h.by_name + '|' + h.by_designation, a = act[k] = act[k] || { name: h.by_name, designation: h.by_designation, today: 0, week: 0 };
    a.week++; if (String(h.at).indexOf(today) === 0) a.today++;
  });
  rows_(USERS).forEach(function (x) {
    if (String(x.active).toLowerCase() === 'no') return;
    var k = x.name + '|' + x.designation; act[k] = act[k] || { name: x.name, designation: x.designation, today: 0, week: 0 };
  });
  var fixes = rows_(LEARNED).filter(function (f) { return f.status === 'approved'; }).map(function (f) {
    return { id: f.id, rule_id: f.rule_id, rule_title: f.rule_title, station: f.station, lc: f.lc, reason_cat: f.reason_cat, by_name: f.by_name, at: f.at };
  });
  var letters = rows_(LETTERS).slice(-10).reverse();
  var assigned = {};
  rows_(CORR).forEach(function (r) { if (r.kind === 'assign') { try { var v = JSON.parse(r.value); assigned[v.drive_id] = v; } catch (e) {} } });
  var gl = rows_('Gates').map(function (g) { return { station: g.station, lc: String(g.lc_no) }; });
  m.last_check = props_().getProperty('AUTO_CHECKED_AT') || '';
  return { user: u, meta: m, exceptions: ex, files: files, calls: calls, upload: rows_('Upload position').slice(0, 45),
           activity: Object.keys(act).map(function (k) { return act[k]; }), fixes: fixes, reasons: REASONS, letters: letters,
           rescan: !!props_().getProperty('GITHUB_TOKEN'), review_from: rf, corr_pending: corrPending, corr: corrWaiting_().rows,
           unmatched: rows_('Unmatched'), assigned: assigned, gates: gl, sop: sopInfo_().current };
}

/** Review list starts from this recording date (older items stay in the sheet but are not shown for review). */
function reviewFrom_() { return props_().getProperty('REVIEW_FROM') || '2026-11-09'; }
function setReviewFrom(token, iso) {
  need_(token, 'super'); iso = isoDay_(iso);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(iso)) throw new Error('Choose a date.');
  props_().setProperty('REVIEW_FROM', iso); return { ok: true, review_from: iso };
}

function getCall(token, fileId, callId) {
  need_(token);
  var r = rows_('Calls').filter(function (x) { return x.file_id === fileId && x.call_id === callId; })[0];
  if (!r) return { utterances: [], checklist: null };
  var ck = null; try { ck = r.checklist ? JSON.parse(r.checklist) : null; } catch (e) {}
  return { utterances: JSON.parse(r.utterances || '[]'), checklist: ck };
}

/** All calls of one recording with transcript and SOP checklist (for the per-recording review and the pattern table). */
function getRecording(token, fileId) {
  need_(token); touch_();
  return { calls: rows_('Calls').filter(function (x) { return x.file_id === fileId; }).map(function (r) {
    var ck = null; try { ck = r.checklist ? JSON.parse(r.checklist) : null; } catch (e) {}
    var ut = []; try { ut = JSON.parse(r.utterances || '[]'); } catch (e) {}
    return { call_id: r.call_id, start: r.start, end: r.end, type: r.type, type_ai: r.type_ai || '', corrected_by: r.corrected_by || '', train: r.train, utterances: ut, checklist: ck };
  }) };
}

/** Reviewer's correction of the AI's transcript: one line's speaker, the whole call's speakers swapped, or the call type.
 *  Saved with who and when, then that recording alone is re-checked straight away (no AI cost). Open to every reviewer. */
var CORR = 'Corrections', CORR_HDR = ['at', 'file_id', 'call_id', 'kind', 'idx', 't', 'value', 'from', 'by_name', 'by_designation', 'by_email', 'at_iso'];
function correctCall(token, fileId, callId, kind, idx, t, value) {
  var u = need_(token);
  if (!{ speaker: 1, swap: 1, type: 1, train_kind: 1 }[kind]) throw new Error('Unknown correction');
  if (kind === 'train_kind' && !{ scheduled: 1, goods: 1 }[value]) throw new Error('Train type must be scheduled or goods');
  if (kind === 'speaker' && !{ SM: 1, GM: 1 }[value]) throw new Error('Speaker must be SM or Gateman');
  if (kind === 'type' && !{ advice: 1, closure: 1, opening: 1, other: 1 }[value]) throw new Error('Unknown call type');
  var call = rows_('Calls').filter(function (r) { return r.file_id === fileId && r.call_id === callId; })[0];
  if (!call) throw new Error('Call not found');
  var from = '';
  if (kind === 'type') from = call.type;
  if (kind === 'speaker') { var ut = []; try { ut = JSON.parse(call.utterances || '[]'); } catch (e) {} from = (ut[+idx] || {}).speaker || ''; if (from === value) return { ok: true, unchanged: true }; }
  var lock = LockService.getScriptLock(); lock.waitLock(20000);
  try {
    tab_(CORR, CORR_HDR).appendRow([now_(), fileId, callId, kind, kind === 'speaker' ? +idx : '', t || '', value || '', from, u.name, u.designation, u.email, isoNow_()]);
    var label = { speaker: 'speaker of line ' + (+idx + 1) + ' (' + (t || '') + ') ' + (from === 'GM' ? 'Gateman' : from) + ' -> ' + (value === 'GM' ? 'Gateman' : value),
                  swap: 'SM and Gateman swapped for the whole call', type: 'call type ' + from + ' -> ' + value,
                  train_kind: 'train type set to ' + (value === 'goods' ? 'goods / non-scheduled' : 'scheduled') }[kind];
    tab_(HISTORY, HIST_HDR).appendRow([now_(), 'CALL|' + fileId + '|' + callId, call.date || '', call.station || '', call.lc || '', 'CORRECTION', from || '', kind,
      u.name, u.designation, u.email, label, '']);
  } finally { lock.releaseLock(); }
  touch_(); ensureTick_();
  return { ok: true, waiting: corrWaiting_().rows };
}

/* ---- Grouping corrections into one re-check (decision 12-11-2026) ----
 * A correction only saves a row. One GitHub run then re-checks every recording with waiting corrections, started by:
 *  - the "Apply corrections & re-check now" button (anyone), or
 *  - automatically, after 20 minutes with no review activity by anyone (max 7 automatic runs a day), or
 *  - the next scheduled / manual check, which always takes the waiting corrections along.
 * If a scheduled check is due within 30 minutes, the automatic start waits for it. */
var CORR_IDLE_MIN = 20, CORR_AUTO_MAX = 7, CORR_SCHED_WINDOW = 30;
function isoNow_() { return fmt_(new Date(), 'yyyy-MM-dd HH:mm:ss'); }
function touch_() { props_().setProperty('REVIEW_ACTIVITY', String(Date.now())); }
function corrWaiting_() {
  var all = rows_(CORR), upto = +(props_().getProperty('CORR_APPLIED_UPTO') || 0), w = all.slice(upto), f = {};
  w.forEach(function (r) { if (r.file_id) f[r.file_id] = 1; });
  return { rows: w.length, files: Object.keys(f), total: all.length };
}
/** Hands the waiting corrections to a run. Returns the comma list of file ids (or '') and marks them as handed over. */
function takeCorrections_() {
  var w = corrWaiting_(); props_().setProperty('CORR_APPLIED_UPTO', String(w.total)); return w.files.join(',');
}
function applyCorrections(token) {
  var u = need_(token), lock = LockService.getScriptLock(); lock.waitLock(20000);
  try {
    var w = corrWaiting_(); if (!w.rows) return { ok: true, nothing: true };
    var st = runState_(); if (st.running) throw new Error('A check is already going on. Your corrections will be taken by the next run automatically.');
    dispatch_('normal', '', u, takeCorrections_());
    return { ok: true, files: w.files.length };
  } finally { lock.releaseLock(); }
}
function ensureTick_() {
  if (ScriptApp.getProjectTriggers().some(function (t) { return t.getHandlerFunction() === 'correctionTick'; })) return;
  ScriptApp.newTrigger('correctionTick').timeBased().everyMinutes(5).create();
}
function minutesToNextScheduled_() {
  var now = new Date(), h = +fmt_(now, 'HH'), m = +fmt_(now, 'mm'), cur = h * 60 + m, best = 1e9;
  RUN_TIMES.forEach(function (hm) { var t = hm[0] * 60 + hm[1], d = (t - cur + 1440) % 1440; if (d < best) best = d; });
  return best;
}
function correctionTick() {
  if (props_().getProperty('SOP_REEVAL') && !runState_().running) {   // a new SOP was saved while a run was going on
    try { dispatch_('reevaluate', '', { name: 'automatic (new SOP)', designation: 'timer', email: '' }, ''); props_().deleteProperty('SOP_REEVAL'); } catch (e) {}
    return;
  }
  var w = corrWaiting_(); if (!w.rows) return;
  var idle = (Date.now() - +(props_().getProperty('REVIEW_ACTIVITY') || 0)) / 60000;
  if (idle < CORR_IDLE_MIN) return;
  if (minutesToNextScheduled_() <= CORR_SCHED_WINDOW) return;            // the scheduled check will take them
  var day = 'CORR_AUTO_' + fmt_(new Date(), 'yyyyMMdd'), n = +(props_().getProperty(day) || 0);
  if (n >= CORR_AUTO_MAX) return;                                        // cap reached: button or next scheduled check
  var lock = LockService.getScriptLock(); if (!lock.tryLock(10000)) return;
  try {
    if (runState_().running) return;
    dispatch_('normal', '', { name: 'automatic (corrections)', designation: 'timer', email: '' }, takeCorrections_());
    props_().setProperty(day, String(n + 1));
  } catch (e) { tab_(RUNS, RUN_HDR).appendRow([now_(), 'reevaluate (correction)', '', 'automatic', 'timer', '', 'failed: ' + e.message]); }
  finally { lock.releaseLock(); }
}
function corrStatus(token) {
  need_(token);
  var w = corrWaiting_(), day = +(props_().getProperty('CORR_AUTO_' + fmt_(new Date(), 'yyyyMMdd')) || 0);
  var idle = (Date.now() - +(props_().getProperty('REVIEW_ACTIVITY') || 0)) / 60000;
  return { waiting: w.rows, files: w.files.length, auto_today: day, auto_max: CORR_AUTO_MAX, idle_min: Math.floor(idle), idle_needed: CORR_IDLE_MIN,
           next_sched_min: minutesToNextScheduled_(), sched_window: CORR_SCHED_WINDOW };
}

/** A reviewer gives the gate and / or date of a clip whose file name did not show them (also to correct a wrong one).
 *  Saved like a correction; the next run (button, idle timer or scheduled) processes or re-checks the clip with it, and the letter counts it. */
function assignFile(token, driveId, fileId, dateIso, station, gates) {
  var u = need_(token);
  driveId = String(driveId || '').trim(); if (!driveId) throw new Error('Recording not found');
  dateIso = dateIso ? isoDay_(dateIso) : ''; station = String(station || '').trim().toUpperCase();
  gates = String(gates || '').split(',').map(function (g) { return g.trim(); }).filter(String);
  if (!dateIso && !station) throw new Error('Give the recording date and / or the gate.');
  if (dateIso && !/^\d{4}-\d{2}-\d{2}$/.test(dateIso)) throw new Error('Date not understood');
  if (station) {
    var known = rows_('Gates').filter(function (g) { return g.station === station; }).map(function (g) { return String(g.lc_no); });
    if (!known.length) throw new Error('Unknown station ' + station);
    var bad = gates.filter(function (g) { return known.indexOf(g) < 0; });
    if (bad.length) throw new Error('Not a gate of ' + station + ': ' + bad.join(', '));
    if (!gates.length) throw new Error('Choose the gate(s) of ' + station + '.');
  }
  var v = { drive_id: driveId, date: dateIso, station: station, gates: gates.join(', '), by: u.name };
  var lock = LockService.getScriptLock(); lock.waitLock(20000);
  try {
    tab_(CORR, CORR_HDR).appendRow([now_(), fileId || '', '', 'assign', '', '', JSON.stringify(v), '', u.name, u.designation, u.email, isoNow_()]);
    tab_(HISTORY, HIST_HDR).appendRow([now_(), 'FILE|' + driveId, dateIso, station, gates.join(', '), 'ASSIGN', '', 'gate/date given', u.name, u.designation, u.email,
      (dateIso ? 'date ' + dmy_(dateIso) + ' ' : '') + (station ? station + ' LC ' + gates.join(', ') : ''), '']);
  } finally { lock.releaseLock(); }
  touch_(); ensureTick_();
  return { ok: true, waiting: corrWaiting_().rows };
}

/* ---- SOP versions. 19-11-2026: SOP 2 in force from a date chosen in the portal.
   31-12-2026: SOP 3 (Railway Board letter 2026/TT-IV/12/7 dated 10.11.2026); an Admin's change is only a proposal until the super-admin approves it. ---- */
var SOP = 'SOP', SOP_HDR = ['at', 'effective_from', 'settings', 'reason', 'by_name', 'by_designation', 'by_email', 'id', 'status', 'decided_by', 'decided_at', 'decision_note'];
var SOP_ITEMS = ['sm_train_number', 'sm_line', 'sm_time', 'sm_pn', 'pn_repeat_information',
                 'gm_gate_closed', 'gm_pn', 'gm_train_number', 'gm_line', 'gm_time', 'pn_repeat_confirmation',
                 'gm_trains_passed', 'opening_pns', 'pn_repeat_opening', 'pn_other', 'pn_repeat_other', 'opened_without_permission'];
var SOP3_DEFAULT = { sm_train_number: 'required', sm_line: 'required', sm_time: 'noted', sm_pn: 'required', pn_repeat_information: 'noted',
                     gm_gate_closed: 'required', gm_pn: 'required', gm_train_number: 'noted', gm_line: 'noted', gm_time: 'noted', pn_repeat_confirmation: 'noted',
                     gm_trains_passed: 'required', opening_pns: 'required', pn_repeat_opening: 'noted', pn_other: 'required', pn_repeat_other: 'noted',
                     opened_without_permission: 'required' };
function sopStatus_(r) { return String(r.status || 'approved').toLowerCase(); }
function appendMap_(sh, obj) {   // append a row by header name (missing columns are created)
  var col = colMap_(sh), row = sh.getLastRow() + 1;
  Object.keys(obj).forEach(function (k) { sh.getRange(row, col(k)).setValue(obj[k]); });
}
function sopInfo_() {
  var all = rows_(SOP), rows = all.filter(function (r) { return sopStatus_(r) === 'approved'; });
  var cur = rows.length ? rows[rows.length - 1] : null, st = null;
  if (cur) { try { st = JSON.parse(cur.settings); } catch (e) { st = null; } }
  var re = null;
  if (cur) {
    var eff = isoDay_(cur.effective_from), n = rows_('Files').filter(function (f) { return f.date >= eff && (+f.listen_v || 1) < 3; }).length;
    re = { count: n, cost: Math.ceil(n * 4.5) };
  }
  var trials = {}; rows_('SopTrial').forEach(function (t) { try { trials[t.id] = { at: t.at, result: JSON.parse(t.result) }; } catch (e) {} });
  return { current: cur ? { effective_from: isoDay_(cur.effective_from), settings: st, reason: cur.reason, by: cur.by_name + ', ' + cur.by_designation, at: cur.at,
                            approved_by: cur.decided_by || '' } : null,
           history: all.slice(-15).reverse().map(function (r) { return { at: r.at, effective_from: isoDay_(r.effective_from), reason: r.reason, by: r.by_name, status: sopStatus_(r), decided_by: r.decided_by || '', note: r.decision_note || '' }; }),
           pending: all.filter(function (r) { return sopStatus_(r) === 'pending'; }).map(function (r) {
             var x = null; try { x = JSON.parse(r.settings); } catch (e) {}
             return { id: r.id, at: r.at, effective_from: isoDay_(r.effective_from), settings: x, reason: r.reason, by: r.by_name + ', ' + r.by_designation, trial: trials[r.id] || null }; }),
           defaults: SOP3_DEFAULT, relisten: re };
}
function getSop(token) { var u = need_(token); var x = sopInfo_(); x.can_edit = true; x.is_super = !!u.super; return x; }
function cleanSop_(settings) {
  var st = { version: 3, items: {}, goods_exempt: !(settings && settings.goods_exempt === false) };
  SOP_ITEMS.forEach(function (k) { var v = settings && settings.items && settings.items[k]; st.items[k] = { required: 1, noted: 1, off: 1 }[v] ? v : SOP3_DEFAULT[k]; });
  return st;
}
/** Any logged-in official: save an SOP change. From the super-admin it is in force at once; from anyone else it waits for the super-admin's approval. */
function saveSop(token, effIso, settings, reason) {
  var u = need_(token);
  effIso = isoDay_(effIso); if (!/^\d{4}-\d{2}-\d{2}$/.test(effIso)) throw new Error('Choose the date from which the new SOP applies.');
  reason = String(reason || '').trim(); if (reason.length < 5) throw new Error('Give the reason / reference for the SOP change.');
  var st = cleanSop_(settings), id = 'P' + Date.now();
  var lock = LockService.getScriptLock(); lock.waitLock(20000);
  try {
    appendMap_(tab_(SOP, SOP_HDR), { at: now_(), effective_from: effIso, settings: JSON.stringify(st), reason: reason, by_name: u.name, by_designation: u.designation, by_email: u.email,
                                     id: id, status: u.super ? 'approved' : 'pending', decided_by: u.super ? u.name + ' (own change)' : '', decided_at: u.super ? now_() : '', decision_note: '' });
    tab_(HISTORY, HIST_HDR).appendRow([now_(), 'SOP', effIso, '', '', 'SOP', '', (u.super ? 'new SOP from ' : 'SOP proposal from ') + dmy_(effIso), u.name, u.designation, u.email, reason, '']);
  } finally { lock.releaseLock(); }
  var x;
  if (u.super) { x = sopInfo_(); x.started = reevalAfterSop_(u); x.approved = true; return x; }
  try {
    MailApp.sendEmail({ to: SUPER, name: 'NI LC Voice Logger Monitoring System, HWH', subject: 'SOP change waiting for your approval',
      body: u.name + ' (' + u.designation + ') proposed an SOP change in force from ' + dmy_(effIso) + '.\n\nReason: ' + reason +
            '\n\nOpen the portal > Settings > SOP approvals to compare and approve or reject it.\n\n- NI LC Voice Logger Monitoring System, HWH' });
  } catch (e) {}
  var trial = false; try { if (!runState_().running) { dispatch_('sop-trial', '', u, id); trial = true; } } catch (e) {}
  x = sopInfo_(); x.pending_saved = true; x.trial_started = trial; return x;
}
function reevalAfterSop_(u) {
  var started = false;
  try { if (!runState_().running) { dispatch_('reevaluate', '', u, ''); started = true; } } catch (e) {}
  if (!started) { props_().setProperty('SOP_REEVAL', '1'); ensureTick_(); }
  return started;
}
/** Super-admin: approve or reject a proposal. */
function decideSop(token, id, approve, note) {
  var u = need_(token, 'super'); note = String(note || '').trim();
  if (!approve && note.length < 3) throw new Error('Give the reason for rejecting.');
  var sh = sheet_(SOP), col = colMap_(sh), v = sh.getDataRange().getDisplayValues(), h = v[0], row = -1, r = null;
  for (var i = 1; i < v.length; i++) if (v[i][h.indexOf('id')] === String(id)) { row = i + 1; r = v[i]; }
  if (row < 0) throw new Error('Proposal not found.');
  if (String(r[h.indexOf('status')]).toLowerCase() !== 'pending') throw new Error('This proposal was already decided.');
  sh.getRange(row, col('status')).setValue(approve ? 'approved' : 'rejected');
  sh.getRange(row, col('decided_by')).setValue(u.name); sh.getRange(row, col('decided_at')).setValue(now_()); sh.getRange(row, col('decision_note')).setValue(note);
  if (approve) sh.getRange(row, col('at')).setValue(now_());   // in force from now: it becomes the latest approved version
  if (approve) {   // keep approved versions in the order they came into force
    var data = sh.getRange(row, 1, 1, sh.getLastColumn()).getValues(); sh.deleteRow(row); sh.appendRow(data[0]);
  }
  tab_(HISTORY, HIST_HDR).appendRow([now_(), 'SOP', isoDay_(r[h.indexOf('effective_from')]), '', '', 'SOP', 'proposal', approve ? 'approved' : 'rejected', u.name, u.designation, u.email,
    (note ? note + ' | ' : '') + 'proposed by ' + r[h.indexOf('by_name')] + ': ' + r[h.indexOf('reason')], '']);
  try {
    var to = r[h.indexOf('by_email')];
    if (to && to !== SUPER) MailApp.sendEmail({ to: to, name: 'NI LC Voice Logger Monitoring System, HWH', subject: 'Your SOP change was ' + (approve ? 'approved' : 'rejected'),
      body: 'Your SOP change (in force from ' + r[h.indexOf('effective_from')] + ') was ' + (approve ? 'approved' : 'rejected') + ' by ' + u.name + '.' + (note ? '\n\nNote: ' + note : '') });
  } catch (e) {}
  var x = sopInfo_(); if (approve) x.started = reevalAfterSop_(u); return x;
}
/** Admin: run (again) the 7-day trial of a proposal (free, no AI). */
function runSopTrial(token, id) {
  var u = need_(token, true);
  if (runState_().running) throw new Error('A check is going on. Try again when it has finished.');
  dispatch_('sop-trial', '', u, String(id)); return { ok: true };
}
/** Re-listen (AI) to the clips from the SOP's date that were heard with older instructions. Spends AI credit: super-admin only. */
function startRelisten(token) {
  var u = need_(token, 'super');
  var x = sopInfo_(); if (!x.current) throw new Error('No new SOP saved yet.');
  if (!x.relisten || !x.relisten.count) return { ok: true, nothing: true };
  if (runState_().running) throw new Error('A check is going on. Try again when it has finished.');
  var today = fmt_(new Date(), 'dd-MM-yyyy');
  dispatch_('full', dmy_(x.current.effective_from) + (dmy_(x.current.effective_from) === today ? '' : ':' + today), u, '');
  return { ok: true, count: x.relisten.count };
}

// ---------------- Settings (super-admin only) ----------------
function getLoginLog(token) {
  need_(token, 'super');
  return rows_(LOGINLOG).slice(-500).reverse();
}
function listSessions(token) {
  need_(token, 'super');
  var p = props_().getProperties(), now = Date.now(), out = [];
  Object.keys(p).forEach(function (k) {
    if (k.indexOf('S_') !== 0) return;
    try { var s = JSON.parse(p[k]); if (s.exp < now) return; var u = findUser_(s.email);
      out.push({ key: k, email: s.email, name: u ? u.name : '', designation: u ? u.designation : '', since: s.at || '', device: s.dev || '', until: fmt_(new Date(s.exp), 'dd-MM-yyyy HH:mm') }); } catch (e) {}
  });
  return out.sort(function (a, b) { return a.name < b.name ? -1 : 1; });
}
function endSession(token, key) {
  var me = need_(token, 'super'); key = String(key || '');
  if (key.indexOf('S_') !== 0) throw new Error('Unknown login.');
  if (key === 'S_' + hash_(token)) throw new Error('This is your own login on this device. Use "Log out" at the top instead.');
  var raw = props_().getProperty(key); if (!raw) return { ok: true };
  var s = JSON.parse(raw), u = findUser_(s.email);
  props_().deleteProperty(key);
  logLogin_('logged out by super-admin', s.email, u ? u.name : '', 'by ' + me.name + (s.dev ? '; device ' + s.dev : ''), '');
  return { ok: true };
}
/** Stations that control more than one NI LC gate (PCOM/ER letter 27.11.2026: second SM to be provided), with recent recordings covering several gates. */
function getSmGates(token) {
  need_(token);
  var by = {};
  rows_('Gates').forEach(function (g) { if (!g.station) return; (by[g.station] = by[g.station] || { station: g.station, gates: [], files: 0, multi: 0, last: '' }).gates.push(String(g.lc_no)); });
  var since = fmt_(new Date(Date.now() - 30 * 86400000), 'yyyy-MM-dd');
  rows_('Files').forEach(function (f) {
    var s = by[f.station]; if (!s || String(f.date) < since) return;
    s.files++; if (String(f.gates || '').split(',').filter(function (x) { return x.trim(); }).length > 1) { s.multi++; if (String(f.date) > s.last) s.last = String(f.date); }
  });
  return Object.keys(by).map(function (k) { return by[k]; }).filter(function (s) { return s.gates.length > 1; })
    .sort(function (a, b) { return b.gates.length - a.gates.length || (a.station < b.station ? -1 : 1); });
}

/** Audio as a data URL (mp3 stored by the daily run in LC Audit Data/audio). */
function getAudio(token, fileId) {
  need_(token);
  var it = DriveApp.getFolderById(meta_().audio_folder_id).getFilesByName(fileId + '.mp3');
  if (!it.hasNext()) throw new Error('This clip\'s audio copy was removed to save Drive space (clean clip older than ' + (meta_().audio_keep_days || 120) + ' days). The transcript stays here and the original recording stays in the S&T Drive folder.');
  return 'data:audio/mpeg;base64,' + Utilities.base64Encode(it.next().getBlob().getBytes());
}

function getHistory(token, key) {
  need_(token);
  return rows_(HISTORY).filter(function (r) { return r.key === key; });
}

// ---------------- decisions ----------------
/**
 * decision: confirmed | rejected | listen.  Not a breach (rejected) needs a reason category.
 * First confirmed/rejected locks the item. Changing a locked item = override: reason (min 10 characters) is compulsory.
 */
function setDecision(token, key, decision, note, reason, reasonCat) {
  var u = need_(token); touch_();
  var kp = String(key).split('|'), cr = rows_(CORR).filter(function (r) { return r.file_id === kp[0] && r.call_id === kp[1]; });
  if (cr.length) {
    var cl = rows_('Calls').filter(function (r) { return r.file_id === kp[0] && r.call_id === kp[1]; })[0] || {};
    if (cr.some(function (r) { return (r.at_iso || '9') > (cl.checked_at || ''); }))
      throw new Error('This call was corrected and is waiting for its re-check. Decide after the re-check, so the decision is on the corrected result.');
  }
  if (!{ confirmed: 1, rejected: 1, listen: 1 }[decision]) throw new Error('Unknown decision');
  reasonCat = String(reasonCat || '').trim();
  if (decision === 'rejected' && REASONS.indexOf(reasonCat) < 0) throw new Error('Choose why it is not a breach.');
  if (decision === 'rejected' && reasonCat === 'Other' && String(note || '').trim().length < 3) throw new Error('For "Other", write the reason in the note.');
  if (decision !== 'rejected') reasonCat = '';
  var lock = LockService.getScriptLock(); lock.waitLock(20000);
  try {
    waitBusy_();
    var sh = sheet_('Exceptions'), col = colMap_(sh), v = sh.getDataRange().getValues(), h = v[0].slice();
    var c = { key: col('key'), d: col('decision'), r: col('reviewer'), g: col('reviewer_designation'), e: col('reviewer_email'),
              t: col('reviewed_at'), n: col('review_note'), oc: col('override_count'), or: col('override_reason'), rc: col('reason_cat') };
    h = sh.getRange(1, 1, 1, sh.getLastColumn()).getValues()[0];
    for (var i = 1; i < v.length; i++) {
      if (v[i][c.key - 1] !== key) continue;
      var cur = String(v[i][c.d - 1] || ''), row = i + 1, at = now_(), override = false;
      if (cur === decision && String(v[i][c.rc - 1] || '') === reasonCat) return { ok: true, unchanged: true };
      if (FINAL[cur]) {
        reason = String(reason || '').trim();
        if (reason.length < 10) throw new Error('This decision is locked (' + cur + ' by ' + v[i][c.r - 1] + '). To override it, give a proper reason (at least 10 characters).');
        override = true;
      }
      sh.getRange(row, c.d).setValue(decision);
      sh.getRange(row, c.r).setValue(u.name); sh.getRange(row, c.g).setValue(u.designation); sh.getRange(row, c.e).setValue(u.email);
      sh.getRange(row, c.t).setValue(at); sh.getRange(row, c.rc).setValue(reasonCat);
      if (note !== undefined && note !== null && !override) sh.getRange(row, c.n).setValue(note);
      var orTxt = '';
      if (override) {
        orTxt = reason + ' — ' + u.name + ', ' + u.designation + ', ' + at;
        sh.getRange(row, c.oc).setValue((Number(v[i][c.oc - 1]) || 0) + 1); sh.getRange(row, c.or).setValue(orTxt);
      }
      var hc = function (n) { var j = h.indexOf(n); return j < 0 ? '' : (v[i][j] || ''); };
      tab_(HISTORY, HIST_HDR).appendRow([at, key, hc('date'), hc('station'), hc('lc'), hc('rule_id'), cur || '(none)', decision,
        u.name, u.designation, u.email, override ? 'OVERRIDE: ' + reason : (note || ''), reasonCat]);
      return { ok: true, override: override, reviewer: u.name, designation: u.designation, at: at, override_reason: orTxt, reason_cat: reasonCat };
    }
    throw new Error('Item not found (it may have been rechecked). Reload the page.');
  } finally { lock.releaseLock(); }
}

/** Audio-unclear clips: 'unclear' = reviewer confirms (goes in the letter); 'ok_recheck' = audio is fine, re-transcribe in the next run. */
function setAudioDecision(token, fileId, decision, note, reason) {
  var u = need_(token);
  if (!{ unclear: 1, empty: 1, ok_recheck: 1 }[decision]) throw new Error('Unknown decision');
  var lock = LockService.getScriptLock(); lock.waitLock(20000);
  try {
    waitBusy_();
    var sh = sheet_('Files'), col = colMap_(sh), v = sh.getDataRange().getValues();
    var c = { id: col('file_id'), d: col('audio_decision'), r: col('audio_reviewer'), g: col('audio_designation'), e: col('audio_email'), t: col('audio_reviewed_at') };
    for (var i = 1; i < v.length; i++) {
      if (v[i][c.id - 1] !== fileId) continue;
      var cur = String(v[i][c.d - 1] || ''), at = now_(), override = false;
      if (cur === decision) return { ok: true, unchanged: true };
      if (cur === 'unclear' || cur === 'empty' || cur === 'ok_recheck') {
        reason = String(reason || '').trim();
        if (reason.length < 10) throw new Error('This audio decision is locked (' + cur + ' by ' + v[i][c.r - 1] + '). To override it, give a proper reason (at least 10 characters).');
        override = true;
      }
      var row = i + 1;
      sh.getRange(row, c.d).setValue(decision); sh.getRange(row, c.r).setValue(u.name); sh.getRange(row, c.g).setValue(u.designation);
      sh.getRange(row, c.e).setValue(u.email); sh.getRange(row, c.t).setValue(at);
      var f = rows_('Files')[i - 1] || {};
      tab_(HISTORY, HIST_HDR).appendRow([at, 'AUDIO|' + fileId, f.date || '', f.station || '', f.gates || '', 'AUDIO', cur || '(none)', decision,
        u.name, u.designation, u.email, override ? 'OVERRIDE: ' + reason : (note || ''), '']);
      return { ok: true, reviewer: u.name, designation: u.designation, at: at };
    }
    throw new Error('Recording not found: ' + fileId);
  } finally { lock.releaseLock(); }
}

// ---------------- Admin: users ----------------
function listUsers(token) {
  need_(token, 'super');
  var us = rows_(USERS).filter(function (u) { return String(u.email).trim().toLowerCase() !== SUPER; }).map(function (u) {
    return { email: u.email, name: u.name, designation: u.designation, role: u.role === 'Admin' ? 'Admin' : 'Reviewer', active: u.active, added_by: u.added_by, added_at: u.added_at }; });
  return { users: us, designations: designations_(), super: SUPER };
}

/** Add or update an official (any email address). No sheet / Drive sharing: the page does all reading and writing. */
function saveUser(token, email, name, designation, role, active) {
  var admin = need_(token, 'super');
  email = String(email || '').trim().toLowerCase(); name = String(name || '').trim(); designation = String(designation || '').trim();
  role = role === 'Admin' ? 'Admin' : 'Reviewer'; active = active === false || String(active).toLowerCase() === 'no' ? 'no' : 'yes';
  if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) throw new Error('Enter a valid email address.');
  if (!name || !designation) throw new Error('Name and designation are required.');
  var known = designations_().map(function (x) { return x.toLowerCase(); });
  if (known.indexOf(designation.toLowerCase()) < 0) sheet_(DESIG).appendRow([designation]);   // free text; remembered as a suggestion
  if (email === SUPER) throw new Error('The super-admin login cannot be changed from the page.');
  var sh = tab_(USERS, USER_HDR), v = sh.getDataRange().getValues(), row = -1;
  for (var i = 1; i < v.length; i++) if (String(v[i][0]).toLowerCase() === email) row = i + 1;
  var rec = [email, name, designation, role, active, admin.name, now_()];
  if (row > 0) sh.getRange(row, 1, 1, rec.length).setValues([rec]); else { sh.appendRow(rec); row = sh.getLastRow(); }
  var ce = colMap_(sh)('can_edit_sop'); sh.getRange(row, ce).setValue('');   // the old per-user SOP right no longer exists
  if (active === 'no') {   // end their sessions
    var p = props_().getProperties();
    Object.keys(p).forEach(function (k) { if (k.indexOf('S_') === 0) { try { if (JSON.parse(p[k]).email === email) props_().deleteProperty(k); } catch (e) {} } });
    logLogin_('made inactive', email, name, 'by ' + admin.name + '; logged out everywhere', '');
  }
  tab_(HISTORY, HIST_HDR).appendRow([now_(), 'USER|' + email, '', '', '', 'USER', '', role + (active === 'no' ? ' (inactive)' : ''), admin.name, admin.designation, admin.email, 'official added / updated: ' + name + ', ' + designation, '']);
  return { ok: true };
}

/** Remove an official completely (their past decisions stay in the sheet and History). */
function deleteUser(token, email) {
  var admin = need_(token, 'super'); email = String(email || '').trim().toLowerCase();
  if (email === SUPER) throw new Error('The super-admin login cannot be deleted.');
  var sh = sheet_(USERS), v = sh.getDataRange().getValues(), done = false;
  for (var i = v.length - 1; i >= 1; i--) if (String(v[i][0]).trim().toLowerCase() === email) { sh.deleteRow(i + 1); done = true; }
  if (!done) throw new Error('Not found: ' + email);
  var p = props_().getProperties();
  Object.keys(p).forEach(function (k) { if (k.indexOf('S_') === 0) { try { if (JSON.parse(p[k]).email === email) props_().deleteProperty(k); } catch (e) {} } });
  tab_(HISTORY, HIST_HDR).appendRow([now_(), 'USER|' + email, '', '', '', 'USER', 'registered', 'deleted', admin.name, admin.designation, admin.email, 'official removed from the login list', '']);
  logLogin_('deleted', email, '', 'by ' + admin.name + '; logged out everywhere', '');
  return { ok: true };
}

var DESIG = 'Designations';
var DEFAULT_DESIG = ['SSE/P.Way/Planning', 'SSE/P.Way', 'JE/P.Way', 'AEN', 'DEN', 'Sr. DEN', 'SSE/Signal', 'JE/Signal', 'ADSTE', 'DSTE', 'Sr. DSTE',
                     'SM', 'TI', 'AOM', 'DOM', 'Sr. DOM', 'Safety Counsellor', 'DSO', 'Sr. DSO'];
function designations_() {
  var sh = sheet_(DESIG);
  if (!sh) { sh = tab_(DESIG, ['designation']); DEFAULT_DESIG.forEach(function (d) { sh.appendRow([d]); }); }
  return rows_(DESIG).map(function (r) { return r.designation; }).filter(String);
}
function addDesignation(token, d) {
  need_(token, 'super'); d = String(d || '').trim(); if (!d) throw new Error('Enter a designation.');
  if (designations_().map(function (x) { return x.toLowerCase(); }).indexOf(d.toLowerCase()) < 0) sheet_(DESIG).appendRow([d]);
  return designations_();
}
function removeDesignation(token, d) {
  need_(token, 'super');
  if (rows_(USERS).some(function (u) { return u.designation === d && String(u.active).toLowerCase() !== 'no'; })) throw new Error('"' + d + '" is used by an active user; change that user first.');
  var sh = sheet_(DESIG), v = sh.getDataRange().getValues();
  for (var i = v.length - 1; i >= 1; i--) if (v[i][0] === d) sh.deleteRow(i + 1);
  return designations_();
}

// ---------------- learning from false flags ----------------
function getLearning(token) {
  need_(token, true);
  var ex = rows_('Exceptions'), learned = rows_(LEARNED), groups = {}, strict = {};
  ex.forEach(function (r) {
    if (r.status === 'withdrawn') return;
    var s = strict[r.rule_id] = strict[r.rule_id] || { rule_id: r.rule_id, rule_title: r.rule_title, flagged: 0, confirmed: 0, rejected: 0, auto: 0 };
    s.flagged++; if (r.decision === 'confirmed') s.confirmed++; if (r.decision === 'rejected') s.rejected++; if (r.auto_fix && !r.decision) s.auto++;
    if (r.decision !== 'rejected' || !r.reason_cat) return;
    var k = [r.rule_id, r.station, r.lc, r.reason_cat].join('|');
    var g = groups[k] = groups[k] || { rule_id: r.rule_id, rule_title: r.rule_title, station: r.station, lc: r.lc, reason_cat: r.reason_cat, count: 0, reviewers: {}, examples: [] };
    g.count++; g.reviewers[r.reviewer] = 1; if (g.examples.length < 3) g.examples.push(r.detail + ' (' + dmy_(r.date) + ')');
  });
  var sugg = Object.keys(groups).map(function (k) { return groups[k]; }).filter(function (g) {
    if (g.count < SUGGEST_AT) return false;
    var prev = learned.filter(function (f) { return f.rule_id === g.rule_id && f.station === g.station && String(f.lc) === String(g.lc) && f.reason_cat === g.reason_cat; });
    if (prev.some(function (f) { return f.status === 'approved' || f.status === 'off'; })) return false;
    var rej = prev.filter(function (f) { return f.status === 'rejected'; });   // re-suggest after 5 more
    return !rej.length || g.count >= Math.max.apply(null, rej.map(function (f) { return +f.count || 0; })) + SUGGEST_AT;
  }).map(function (g) { g.reviewers = Object.keys(g.reviewers); return g; });
  return { suggestions: sugg, learned: learned.reverse(), strictness: Object.keys(strict).map(function (k) { return strict[k]; }) };
}

function decideSuggestion(token, s, approve, note) {
  var u = need_(token, 'super');
  var lock = LockService.getScriptLock(); lock.waitLock(20000);
  try {
    var sh = tab_(LEARNED, LEARN_HDR), id = sh.getLastRow();   // running number
    sh.appendRow([id, s.rule_id, s.rule_title, s.station, s.lc, s.reason_cat, s.count, approve ? 'approved' : 'rejected', u.name + ', ' + u.designation, now_(), note || '']);
    if (approve) applyFix_({ id: String(id), rule_id: s.rule_id, station: s.station, lc: String(s.lc) }, true);
    return { ok: true, id: id };
  } finally { lock.releaseLock(); }
}

function setFixActive(token, id, on) {
  var u = need_(token, 'super');
  var lock = LockService.getScriptLock(); lock.waitLock(20000);
  try {
    var sh = sheet_(LEARNED), v = sh.getDataRange().getValues();
    for (var i = 1; i < v.length; i++) {
      if (String(v[i][0]) !== String(id)) continue;
      sh.getRange(i + 1, 8).setValue(on ? 'approved' : 'off');
      sh.getRange(i + 1, 11).setValue((v[i][10] ? v[i][10] + '; ' : '') + (on ? 'switched on' : 'switched off') + ' by ' + u.name + ' ' + now_());
      applyFix_({ id: String(id), rule_id: v[i][1], station: v[i][3], lc: String(v[i][4]) }, on);
      return { ok: true };
    }
    throw new Error('Fix not found');
  } finally { lock.releaseLock(); }
}

/** Mark (or unmark) unreviewed matching flags as auto-cleared. 1 in 10 stays as a spot-check (same rule as the daily run). */
function applyFix_(f, on) {
  waitBusy_();
  var sh = sheet_('Exceptions'), col = colMap_(sh), v = sh.getDataRange().getValues(), h = v[0];
  var ix = function (n) { return h.indexOf(n); };
  var cA = col('auto_fix'), cS = col('sample_check');
  for (var i = 1; i < v.length; i++) {
    var r = v[i]; if (r[ix('decision')] || r[ix('status')] === 'withdrawn') continue;
    if (on) {
      if (r[ix('auto_fix')]) continue;
      if (r[ix('rule_id')] !== f.rule_id) continue;
      if (f.station && f.station !== '*' && r[ix('station')] !== f.station) continue;
      if (f.lc && f.lc !== '*' && String(r[ix('lc')]) !== f.lc) continue;
      sh.getRange(i + 1, cA).setValue(f.id); sh.getRange(i + 1, cS).setValue(md5mod10_(String(r[ix('key')])) === 0 ? 'yes' : '');
    } else if (String(r[ix('auto_fix')]) === f.id) {
      sh.getRange(i + 1, cA).setValue(''); sh.getRange(i + 1, cS).setValue('');
    }
  }
}

// ---------------- rescan (starts the GitHub run) ----------------
function rescan(token, mode, dates) {
  var u = need_(token);
  mode = { normal: 'normal', reevaluate: 'reevaluate', full: 'full' }[mode];
  if (!mode) throw new Error('Unknown mode');
  if (mode !== 'normal' && u.role !== 'Admin') throw new Error('Only an administrator can run a recheck.');
  dates = String(dates || '').trim();
  if (dates && !/^\d{2}-\d{2}-\d{4}(:\d{2}-\d{2}-\d{4})?$/.test(dates)) throw new Error('Dates must look like 09-11-2026 or 01-11-2026:05-11-2026.');
  if (mode === 'full' && !dates) throw new Error('Full re-transcribe needs a date or a date range.');
  var gh = props_().getProperty('GITHUB_TOKEN'); if (!gh) throw new Error('The GitHub key is not set up yet (Script properties > GITHUB_TOKEN).');
  var st = rescanStatus(token);
  if (st.running) throw new Error('A run is already in progress (' + st.text + '). Please wait for it to finish.');
  dispatch_(mode, dates, u, mode === 'full' ? '' : takeCorrections_());
  return { ok: true };
}

function dispatch_(mode, dates, u, files) {
  var gh = props_().getProperty('GITHUB_TOKEN'); if (!gh) throw new Error('The GitHub key is not set up yet (Script properties > GITHUB_TOKEN).');
  var res = UrlFetchApp.fetch('https://api.github.com/repos/' + REPO + '/actions/workflows/' + WORKFLOW + '/dispatches', {
    method: 'post', contentType: 'application/json', muteHttpExceptions: true,
    headers: { Authorization: 'Bearer ' + gh, Accept: 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28' },
    payload: JSON.stringify({ ref: 'main', inputs: { dates: dates || '', mode: mode, file_id: files || '' } })
  });
  var ok = res.getResponseCode() === 204;
  if (ok && mode === 'normal') props_().setProperty('AUTO_LAST_DISPATCH', String(Date.now()));
  tab_(RUNS, RUN_HDR).appendRow([now_(), mode + (files ? ' + corrections' : ''), dates || '', u.name, u.designation, u.email, ok ? 'started' : 'failed ' + res.getResponseCode()]);
  if (!ok) throw new Error('GitHub refused the request (' + res.getResponseCode() + '): ' + res.getContentText().slice(0, 200));
}

/** Automatic runs. GitHub's own timer was delaying runs by hours, so the page's server starts them instead (Google triggers fire within about 15 minutes). */
var RUN_TIMES = [[7, 5], [11, 0], [14, 0], [17, 0], [19, 5]];
function scheduledRun() {
  try {
    // The 07:05 run always goes (it builds the day's upload position for the letter). Later runs start only when something
    // is waiting: a clip uploaded since the last run, or a correction. Each GitHub run costs at least 1-2 minutes of the
    // monthly allowance even when it finds nothing.
    var hour = +fmt_(new Date(), 'H'), p = props_();
    var held = /limit|stt_credit/.test(String(meta_().ai_status || ''));   // clips held back by an AI limit: retry them
    if (hour >= 9 && !held && !corrWaiting_().rows && !newUploadsSince_(+(p.getProperty('AUTO_LAST_DISPATCH') || 0) - 10 * 60000)) {
      p.setProperty('AUTO_CHECKED_AT', now_());           // counts as a check for the "did not run" warning on Home
      return;
    }
    dispatch_('normal', '', { name: 'automatic', designation: 'timer', email: '' }, takeCorrections_());
  }
  catch (e) { tab_(RUNS, RUN_HDR).appendRow([now_(), 'normal', '', 'automatic', 'timer', '', 'failed: ' + e.message]); }
}
/** True when an audio or video file has been added to Drive since the given time (ms), not counting this tool's own mp3 copies. */
function newUploadsSince_(ms) {
  if (!ms) return true;
  var since = Utilities.formatDate(new Date(ms), 'UTC', "yyyy-MM-dd'T'HH:mm:ss");
  var own = String(meta_().audio_folder_id || '');
  var it = DriveApp.searchFiles("modifiedDate > '" + since + "' and trashed = false and (mimeType contains 'audio/' or mimeType contains 'video/')");
  for (var n = 0; it.hasNext() && n < 200; n++) {
    var f = it.next(), ps = f.getParents(), mine = false;
    while (ps.hasNext()) if (ps.next().getId() === own) mine = true;
    if (!mine) return true;
  }
  return false;
}
/** Run once from the editor: (re)creates the five daily timers. */
function installSchedule() {
  ScriptApp.getProjectTriggers().forEach(function (t) { if (t.getHandlerFunction() === 'scheduledRun') ScriptApp.deleteTrigger(t); });
  RUN_TIMES.forEach(function (hm) { ScriptApp.newTrigger('scheduledRun').timeBased().atHour(hm[0]).nearMinute(hm[1]).everyDays(1).inTimezone('Asia/Kolkata').create(); });
  ensureTick_();
  Logger.log('Timers: ' + ScriptApp.getProjectTriggers().length);
}

function rescanStatus(token) { need_(token); return runState_(); }
function runState_() {
  var gh = props_().getProperty('GITHUB_TOKEN'); if (!gh) return { configured: false, text: 'not set up' };
  var res = UrlFetchApp.fetch('https://api.github.com/repos/' + REPO + '/actions/workflows/' + WORKFLOW + '/runs?per_page=5', {
    muteHttpExceptions: true, headers: { Authorization: 'Bearer ' + gh, Accept: 'application/vnd.github+json' } });
  if (res.getResponseCode() !== 200) return { configured: true, text: 'status unavailable (' + res.getResponseCode() + ')' };
  var all = JSON.parse(res.getContentText()).workflow_runs || [];
  var r = all.filter(function (x) { return x.status === 'in_progress'; })[0] || all[0];   // a run that is working beats one waiting in the queue
  if (!r) return { configured: true, text: 'no runs yet' };
  var st0 = new Date(r.run_started_at || r.created_at), started = fmt_(st0, 'dd-MM-yyyy HH:mm');
  var running = r.status === 'in_progress' || ((r.status === 'queued' || r.status === 'waiting' || r.status === 'pending') && (Date.now() - st0) < 30 * 60000);
  return { configured: true, id: r.id, running: running, status: r.status, conclusion: r.conclusion, started: started,
           text: (r.display_title || r.name) + ' – ' + (running ? 'running since ' + started : (r.conclusion === 'success' ? 'finished OK' : 'finished: ' + r.conclusion) + ' (started ' + started + ')') };
}

/** Everything the progress box needs: GitHub run state, the run's own progress note, who started it. */
function getProgress(token) {
  var u = need_(token), run = rescanStatus(token), pr = {};
  try { var sh = sheet_('Progress'); if (sh) pr = JSON.parse(String(sh.getRange('A1').getValue() || '{}')); } catch (e) {}
  var last = rows_(RUNS).filter(function (r) { return /started/.test(r.result); }).pop() || {};
  var by = last.by_name ? last.by_name + (last.by_designation && last.by_designation !== 'timer' ? ', ' + last.by_designation : '') : '';
  var canStop = run.running && (u.role === 'Admin' || (last.by_email && last.by_email === u.email));
  return { run: run, progress: pr, by: by, by_email: last.by_email || '', mode: last.mode || pr.mode || '', can_stop: !!canStop };
}

/** Stop the running check. Clips already finished are kept (the next run adds them to the register); the rest wait for the next run. */
function stopRun(token) {
  var u = need_(token), p = getProgress(token);
  if (!p.run.running) throw new Error('No run is going on.');
  if (!p.can_stop) throw new Error('Only the administrator or the person who started this run can stop it.');
  var gh = props_().getProperty('GITHUB_TOKEN');
  var res = UrlFetchApp.fetch('https://api.github.com/repos/' + REPO + '/actions/runs/' + p.run.id + '/cancel', {
    method: 'post', muteHttpExceptions: true, headers: { Authorization: 'Bearer ' + gh, Accept: 'application/vnd.github+json' } });
  var ok = res.getResponseCode() === 202;
  tab_(RUNS, RUN_HDR).appendRow([now_(), 'stop', '', u.name, u.designation, u.email, ok ? 'stop requested' : 'stop failed ' + res.getResponseCode()]);
  if (!ok) throw new Error('GitHub refused to stop the run (' + res.getResponseCode() + ').');
  return { ok: true };
}

/** Number of clips uploaded for a recording day (for the re-listen confirmation). */
function countClips(token, iso) {
  need_(token, true); iso = isoDay_(iso);
  return rows_('Uploads').filter(function (r) { return r.recording_date === iso; }).length;
}

// ---------------- reports (download through the page) ----------------
function reportsFolder_(sub) {
  var f = DriveApp.getFolderById(meta_().reports_folder_id);
  if (!sub) return f;
  var it = f.getFoldersByName(sub); return it.hasNext() ? it.next() : f.createFolder(sub);
}
function listReports(token) {
  need_(token);
  var out = [], add = function (folder, prefix) {
    var it = folder.getFiles();
    while (it.hasNext()) { var x = it.next(); out.push({ id: x.getId(), name: prefix + x.getName(), size: x.getSize(), updated: fmt_(x.getLastUpdated(), 'dd-MM-yyyy HH:mm'), t: x.getLastUpdated().getTime() }); }
  };
  var root = reportsFolder_(); add(root, '');
  var fs = root.getFolders(); while (fs.hasNext()) { var f = fs.next(); add(f, f.getName() + ' / '); }
  return out.sort(function (a, b) { return b.t - a.t; }).slice(0, 200);
}
function downloadReport(token, id) {
  need_(token);
  var f = DriveApp.getFileById(id), p = f.getParents(), rid = meta_().reports_folder_id, ok = false;
  while (p.hasNext()) { var x = p.next(); if (x.getId() === rid) ok = true; var q = x.getParents(); while (q.hasNext()) if (q.next().getId() === rid) ok = true; }
  if (!ok) throw new Error('Not a report file.');
  return { name: f.getName(), mime: f.getMimeType(), b64: Utilities.base64Encode(f.getBlob().getBytes()) };
}

// ---------------- daily letter (Word) ----------------
function letterData_(recIso) {
  var m = meta_(), cutT = m.cutoff_time || '07:00', cutD = +(m.cutoff_days_after || 1);
  var rd = recIso.split('-'), cutDate = new Date(+rd[0], +rd[1] - 1, +rd[2] + cutD);
  var gates = rows_('Gates'), ups = rows_('Uploads');
  var day = ups.filter(function (x) { return x.recording_date === recIso; });
  var table = gates.map(function (g) {
    var on = 0, late = 0;
    day.forEach(function (x) {
      if (x.station !== g.station) return;
      var gl = String(x.gates || '').split(',').map(function (s) { return s.trim(); });
      if (gl.indexOf(String(g.lc_no)) < 0) return;
      if (x.on_time === 'yes') on++; else if (x.on_time === 'no') late++;
    });
    return { station: g.station, lc: g.lc_no, section: g.section, aen: g.aen, on: on, late: late };
  });
  var stationOnly = {}, unknown = 0;
  day.forEach(function (x) {
    if (!x.station) { unknown++; return; }
    if (x.gates) return;
    var s = stationOnly[x.station] = stationOnly[x.station] || { station: x.station, on: 0, late: 0 };
    if (x.on_time === 'yes') s.on++; else s.late++;
  });
  var files = rows_('Files').filter(function (f) { return f.date === recIso; });
  var tag = function (f) { return f.station + ' ' + String(f.gates || '').replace(/\s+/g, ''); };
  var unclear = files.filter(function (f) { return f.audio_decision === 'unclear'; }).map(tag);
  var empty = files.filter(function (f) { return f.audio_decision === 'empty'; }).map(tag);
  var lastLetter = rows_(LETTERS).filter(function (l) { return l.generated_iso; }).map(function (l) { return l.generated_iso; }).sort().pop();
  var since = lastLetter ? new Date(lastLetter) : new Date(Date.now() - 86400000);
  var sinceTxt = fmt_(since, 'yyyy-MM-dd HH:mm');
  var lateEarlier = ups.filter(function (x) { return x.recording_date < recIso && x.on_time === 'no' && x.uploaded_at > sinceTxt; }).map(function (x) {
    return { station: x.station, lc: x.gates || '(gate not identifiable)', rec: dmy_(x.recording_date), uploaded: dmy_(x.uploaded_at.slice(0, 10)) + ' ' + x.uploaded_at.slice(11) };
  });
  return { recIso: recIso, cutTime: cutT, cutDate: fmt_(cutDate, 'dd-MM-yyyy'), table: table, stationOnly: Object.keys(stationOnly).map(function (k) { return stationOnly[k]; }),
           unknown: unknown, unclear: unclear, empty: empty, lateEarlier: lateEarlier, since: lastLetter ? fmt_(since, 'dd-MM-yyyy HH:mm') : '' };
}

function makeLetter(token, recDate) {
  var u = need_(token), recIso = isoDay_(recDate);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(recIso)) throw new Error('Choose the recording date.');
  var d = letterData_(recIso), now = new Date();
  var doc = DocumentApp.create('LC upload letter ' + recIso + ' (temp)'), b = doc.getBody();
  b.setMarginTop(50).setMarginBottom(50).setMarginLeft(60).setMarginRight(50);
  var st = {}; st[DocumentApp.Attribute.FONT_FAMILY] = 'Arial'; st[DocumentApp.Attribute.FONT_SIZE] = 11; b.setAttributes(st);
  // One A4 page (decision 18-11-2026): one table of exceptions, gates written as comma lists.
  b.setMarginTop(42).setMarginBottom(42).setMarginLeft(56).setMarginRight(48);
  var st2 = {}; st2[DocumentApp.Attribute.FONT_SIZE] = 10.5; b.setAttributes(st2);
  var J = DocumentApp.HorizontalAlignment.JUSTIFY;
  var P = function (t, bold, align) { var p = b.appendParagraph(t || ''); p.setBold(!!bold); if (align) p.setAlignment(align); p.setSpacingAfter(3); p.setSpacingBefore(0); p.setLineSpacing(1.1); return p; };
  var p0 = b.getParagraphs()[0]; p0.setText('EASTERN RAILWAY'); p0.setBold(true); p0.setAlignment(DocumentApp.HorizontalAlignment.CENTER);
  P('Date: ' + fmt_(now, 'dd-MM-yyyy'), false, DocumentApp.HorizontalAlignment.RIGHT);
  P('To'); P('Sr. DSTE/Co/HWH');
  P('Sub: Uploading of voice-logger recordings of NI LC gates – position of ' + dmy_(recIso) + '.', true);
  var miss = d.table.filter(function (r) { return !r.on && !r.late; }), late = d.table.filter(function (r) { return !r.on && r.late; });
  var ok = d.table.filter(function (r) { return r.on; }).length;
  var noGate = d.stationOnly.map(function (x) { return x.station + ' (' + (x.on + x.late) + ' clip' + (x.on + x.late > 1 ? 's' : '') + ')'; });
  if (d.unknown) noGate.push(d.unknown + ' clip(s) with no station');
  P('Recordings of ' + dmy_(recIso) + ' were due on Google Drive by ' + d.cutTime + ' hrs of ' + d.cutDate + ' (upload time as recorded by Google Drive). Of ' + d.table.length +
    ' NI LC gates, recordings of ' + ok + ' gates were received in time. The exceptions are given below.').setAlignment(J);
  var gl = function (rows) { return rows.length ? rows.map(function (r) { return r.station + ' ' + r.lc; }).join(', ') : 'Nil'; };
  var cells = [['Sl', 'Exception', 'Gates', 'LC gates (station LC no.)'],
    ['1', 'Recording not uploaded', String(miss.length), gl(miss)],
    ['2', 'Uploaded after ' + d.cutTime + ' hrs', String(late.length), gl(late)],
    ['3', 'Recording empty / incomplete', String(d.empty.length), d.empty.length ? d.empty.join(', ') : 'Nil'],
    ['4', 'Recording unclear', String(d.unclear.length), d.unclear.length ? d.unclear.join(', ') : 'Nil'],
    ['5', 'Gate not identifiable from file name', String(noGate.length), noGate.length ? noGate.join(', ') : 'Nil']];
  var t = b.appendTable(cells); styleTable_(t);
  t.setColumnWidth(0, 26); t.setColumnWidth(1, 150); t.setColumnWidth(2, 40);
  P('Late uploads of earlier days received ' + (d.since ? 'since the last letter (' + d.since + ' hrs)' : 'in the last 24 hours') + ': ' +
    (d.lateEarlier.length ? d.lateEarlier.map(function (r) { return r.station + ' ' + r.lc + ' (' + r.rec + ')'; }).join(', ') : 'Nil') + '.').setAlignment(J);
  P('It is requested to ensure that the recordings of all NI LC gates are uploaded within the stipulated time, that defective recordings are attended to, and that every file name carries the station and LC number.').setAlignment(J);
  P(''); P('');
  P('Engg/CNL/HWH', true, DocumentApp.HorizontalAlignment.RIGHT);
  P('Copy to: PS to DRM/HWH – for kind information of DRM/HWH.');
  doc.saveAndClose();
  var blob = UrlFetchApp.fetch('https://docs.google.com/document/d/' + doc.getId() + '/export?format=docx',
    { headers: { Authorization: 'Bearer ' + ScriptApp.getOAuthToken() } }).getBlob();
  var name = 'LC_upload_letter_' + dmy_(recIso) + '_issued_' + fmt_(now, 'dd-MM-yyyy_HHmm') + '.docx';
  blob.setName(name);
  var saved = reportsFolder_('letters').createFile(blob);
  DriveApp.getFileById(doc.getId()).setTrashed(true);
  tab_(LETTERS, LETTER_HDR).appendRow([now_(), now.toISOString(), recIso, u.name, u.designation, u.email, name, saved.getId()]);
  return { name: name, mime: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', b64: Utilities.base64Encode(blob.getBytes()) };
}

function styleTable_(t) {
  t.setBorderWidth(0.5);
  for (var r = 0; r < t.getNumRows(); r++) {
    var row = t.getRow(r);
    for (var c = 0; c < row.getNumCells(); c++) {
      var cell = row.getCell(c); cell.setPaddingTop(2).setPaddingBottom(2).setPaddingLeft(4).setPaddingRight(4);
      var txt = cell.editAsText(); txt.setFontSize(9.5); if (r === 0) txt.setBold(true);
      if (r === 0) cell.setBackgroundColor('#e5e7eb');
    }
  }
}

// ---------------- exception report (PDF) ----------------
function esc_(s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }
var DEC_TXT = { confirmed: 'Confirmed breach', rejected: 'Not a breach', listen: 'Listen again later' };

function exportPdf(token, f) {
  var u = need_(token); f = f || {};
  var from = isoDay_(f.from), to = isoDay_(f.to), m = meta_();
  var ex = rows_('Exceptions').filter(function (r) {
    if (r.status === 'withdrawn') return false;
    if (from && r.date < from) return false; if (to && r.date > to) return false;
    if (f.station && r.station !== f.station) return false;
    if (f.status === 'pending') return !r.decision || r.decision === 'listen';
    if (f.status === 'confirmed') return r.decision === 'confirmed';
    if (f.status === 'rejected') return r.decision === 'rejected';
    return true;
  });
  var calls = {}; rows_('Calls').forEach(function (c) { calls[c.file_id + '|' + c.call_id] = c; });
  var hist = {}; rows_(HISTORY).forEach(function (h) { if (/^OVERRIDE/.test(h.reason_or_note)) (hist[h.key] = hist[h.key] || []).push(h); });
  var groups = {}, order = [];
  ex.forEach(function (e) { var k = e.file_id + '|' + e.call_id; if (!groups[k]) { groups[k] = []; order.push(k); } groups[k].push(e); });
  var byStation = {}, byRule = {};
  ex.forEach(function (e) {
    var s = byStation[e.station] = byStation[e.station] || { n: 0, c: 0, r: 0, p: 0 }, q = byRule[e.rule_title] = byRule[e.rule_title] || { n: 0, c: 0, r: 0, p: 0 };
    [s, q].forEach(function (x) { x.n++; if (e.decision === 'confirmed') x.c++; else if (e.decision === 'rejected') x.r++; else x.p++; });
  });
  var now = new Date(), period = (from ? dmy_(from) : 'start') + ' to ' + (to ? dmy_(to) : 'date');
  var h = '<html><head><style>body{font-family:Arial,sans-serif;font-size:9.5pt;color:#111}h1{font-size:15pt;margin:0}h2{font-size:12pt;margin:14px 0 4px}' +
    'table{border-collapse:collapse;width:100%;margin:4px 0}td,th{border:0.5pt solid #999;padding:3px 5px;vertical-align:top;text-align:left}th{background:#e5e7eb}' +
    '.call{border:0.5pt solid #666;margin:8px 0;padding:6px;page-break-inside:avoid}.m{color:#444;font-size:8.5pt}.c{color:#b91c1c;font-weight:bold}.r{color:#15803d;font-weight:bold}.p{color:#92400e;font-weight:bold}</style></head><body>' +
    '<h1>NI LC Voice Logger Monitoring System, HWH – Exception report</h1>' +
    '<div class="m">Period: ' + esc_(period) + ' · Station: ' + esc_(f.station || 'All') + ' · Showing: ' + esc_({ pending: 'waiting for review', confirmed: 'confirmed breaches', rejected: 'not a breach', all: 'all' }[f.status] || 'all') +
    '<br>Generated ' + fmt_(now, 'dd-MM-yyyy HH:mm') + ' hrs by ' + esc_(u.name + ', ' + u.designation) + '. ' + esc_(m.cutoff_rule || '') + '</div>' +
    '<h2>Summary</h2><table><tr><th>Station</th><th>Items flagged</th><th>Confirmed</th><th>Not a breach</th><th>Pending</th></tr>' +
    Object.keys(byStation).sort().map(function (k) { var x = byStation[k]; return '<tr><td>' + esc_(k) + '</td><td>' + x.n + '</td><td>' + x.c + '</td><td>' + x.r + '</td><td>' + x.p + '</td></tr>'; }).join('') +
    '</table><table><tr><th>SOP rule</th><th>Items flagged</th><th>Confirmed</th><th>Not a breach</th><th>Pending</th></tr>' +
    Object.keys(byRule).sort().map(function (k) { var x = byRule[k]; return '<tr><td>' + esc_(k) + '</td><td>' + x.n + '</td><td>' + x.c + '</td><td>' + x.r + '</td><td>' + x.p + '</td></tr>'; }).join('') +
    '</table><h2>Calls (' + order.length + ')</h2>';
  order.forEach(function (k, i) {
    var it = groups[k], e = it[0], c = calls[k] || {}, ck = null;
    try { ck = c.checklist ? JSON.parse(c.checklist) : null; } catch (x) {}
    h += '<div class="call"><b>' + (i + 1) + '. ' + esc_(dmy_(e.date)) + ' · ' + esc_(e.station) + ' · LC ' + esc_(e.lc) + ' · Train ' + esc_(e.train || 'not heard') + '</b>' +
      '<div class="m">' + esc_(e.call_type) + ' · ' + esc_(e.call_start) + '–' + esc_(e.call_end) + ' in ' + esc_(e.recording) + '</div>';
    if (ck && ck.rows && ck.rows.length) {
      var a = ck.first === 'SM' ? 'Station Master said' : 'Gateman said', b2 = ck.first === 'SM' ? 'Gateman repeated' : 'SM acknowledged';
      h += '<table><tr><th>SOP item</th><th>' + a + '</th><th>' + b2 + '</th></tr>' + ck.rows.map(function (r) {
        var cell = function (ok, t) { return ok === null || ok === undefined ? esc_(t || '') : (ok ? '✓ ' : '✗ ') + esc_(t || (ok ? '' : 'missing')); };
        return '<tr><td>' + esc_(r[0]) + '</td><td>' + cell(r[1], r[2]) + '</td><td>' + cell(r[3], r[4]) + '</td></tr>';
      }).join('') + '</table>';
    }
    h += '<table><tr><th>SOP gap found</th><th>Decision</th><th>By / when</th><th>Reason / note</th></tr>' + it.map(function (x) {
      var d = x.decision ? '<span class="' + (x.decision === 'confirmed' ? 'c' : x.decision === 'rejected' ? 'r' : 'p') + '">' + esc_(DEC_TXT[x.decision] || x.decision) + '</span>' :
        (x.auto_fix ? 'Auto-cleared (learned fix #' + esc_(x.auto_fix) + ')' : '<span class="p">Pending</span>');
      var ov = (hist[x.key] || []).map(function (o) { return '<br><i>Override ' + esc_(o.at) + ': ' + esc_(o.from) + ' → ' + esc_(o.to) + ' by ' + esc_(o.by_name) + ' – ' + esc_(String(o.reason_or_note).replace(/^OVERRIDE: /, '')) + '</i>'; }).join('');
      return '<tr><td><b>' + esc_(x.rule_title) + '</b><br>' + esc_(x.detail) + '</td><td>' + d + '</td><td>' + esc_(x.reviewer ? x.reviewer + ', ' + x.reviewer_designation + ', ' + x.reviewed_at : '') +
        '</td><td>' + esc_([x.reason_cat, x.review_note].filter(String).join(' – ')) + ov + '</td></tr>';
    }).join('') + '</table></div>';
  });
  if (!order.length) h += '<p>No items for this selection.</p>';
  h += '<p class="m">Designed &amp; developed by Anindya Nandy, SSE/P.Way/Planning, Howrah Division</p></body></html>';
  var name = 'Exception_report_' + period.replace(/ /g, '_') + '_' + fmt_(now, 'dd-MM-yyyy_HHmm') + '.pdf';
  var pdf = Utilities.newBlob(h, 'text/html', 'r.html').getAs('application/pdf').setName(name);
  reportsFolder_('exception_reports').createFile(pdf);
  return { name: name, mime: 'application/pdf', b64: Utilities.base64Encode(pdf.getBytes()) };
}

/** Run once from the editor after pasting: creates new tabs and asks for permissions. */
function setup() {
  [[USERS, USER_HDR], [HISTORY, HIST_HDR], [LEARNED, LEARN_HDR], [LETTERS, LETTER_HDR], [RUNS, RUN_HDR]].forEach(function (x) { tab_(x[0], x[1]); });
  designations_();
  Logger.log('Mail quota left today: ' + MailApp.getRemainingDailyQuota());
  Logger.log('Reports folder: ' + reportsFolder_().getName());
  DocumentApp.create('permission check').getId();
  UrlFetchApp.fetch('https://api.github.com', { muteHttpExceptions: true });
}

// ================= PN register check (ER correction slip 27 to G&SR, 22.12.2026, SR 16.03 [iii] para 3) =================
// The system keeps its own gate register from the recordings (tab PNCalls, filled by each check, from 26-12-2026).
// Reviewers upload photos of the gate's written register for any dates (or "last 7 days"); a FREE-tier Gemini key reads the
// handwritten 12 columns; every row is compared with the recording; reviewers confirm or reject each difference; confirmed ones
// go to the "Register exceptions" report (portal only). Times within +/-5 minutes match; train numbers and PNs must match digit by digit.
var REGCHK = 'RegChecks', REGCHK_HDR = ['check_id', 'lc', 'station', 'from', 'to', 'at', 'by_name', 'by_designation', 'by_email', 'photos', 'pages_read', 'status', 'note'];
var REGROW = 'RegRows', REGROW_HDR = ['check_id', 'item', 'date', 'train', 'result', 'column', 'register', 'recording', 'detail', 'photo', 'conf',
                                      'decision', 'reason', 'by_name', 'by_designation', 'by_email', 'decided_at', 'history'];
var REG_TOL_MIN = 5;
var REG_COLS = ['date', 'train', 'dir', 'ask_time', 'close_time', 'close_pn_sm', 'close_pn_gm', 'lv', 'open_ask_time', 'open_time', 'open_pn_gm', 'open_pn_sm'];
var REG_COL_NAME = { date: 'Date (1)', train: 'Train No. (2)', dir: 'Up/Dn (2)', ask_time: 'Closing: asking by SM (3)', close_time: 'Closing time (4)', close_pn_sm: 'Closing PN – SM (5)',
                     close_pn_gm: 'Closing PN – Gateman (6)', lv: 'LV indicator verified (7)', open_ask_time: 'Opening: ask by Gateman (8)', open_time: 'Opening time (9)',
                     open_pn_gm: 'Opening PN – Gateman (10)', open_pn_sm: 'Opening PN – SM (11)' };

function hm_(s) { var m = String(s || '').match(/(\d{1,2})[:.](\d{2})/); return m ? ('0' + (+m[1])).slice(-2) + ':' + m[2] : ''; }
function mins_(s) { var h = hm_(s); return h ? +h.slice(0, 2) * 60 + +h.slice(3) : null; }
function digits_(s) { return String(s || '').replace(/[০-৯]/g, function (c) { return '০১২৩৪৫৬৭৮৯'.indexOf(c); }).replace(/[०-९]/g, function (c) { return '०१२३४५६७८९'.indexOf(c); }).replace(/\D/g, '').replace(/^0+/, ''); }
function lcMatch_(cellLc, lc) {
  var a = String(cellLc || '').split(',').map(function (x) { return x.trim().toUpperCase(); }), b = String(lc).trim().toUpperCase();
  return a.some(function (x) { return x === b || x.replace(/[A-Z\/].*$/, '') === b.replace(/[A-Z\/].*$/, '') && x.replace(/^\d+/, '').replace('/', '') === b.replace(/^\d+/, '').replace('/', ''); });
}

/** The system's register for one gate and date range, one row per train, in the 12 columns of the gate register. */
function pnRegister_(lc, from, to) {
  var calls = rows_('PNCalls').filter(function (r) { return r.date >= from && r.date <= to && lcMatch_(r.lc, lc); });
  calls.sort(function (a, b) { return a.date < b.date ? -1 : a.date > b.date ? 1 : (String(a.seq) < String(b.seq) ? -1 : String(a.seq) > String(b.seq) ? 1 : 0); });
  var out = [], open = [], day = '';
  function flush() { open.forEach(function (r) { out.push(r); }); open = []; }
  calls.forEach(function (c) {
    if (c.date !== day) { flush(); day = c.date; }
    var src = { file_id: c.file_id, recording: c.recording, time_src: c.time_src };
    if (c.type === 'advice') {
      open.push({ date: c.date, train: c.train, dir: c.dir, ask_time: c.time, close_time: '', close_pn_sm: c.sm_pn, close_pn_gm: '', lv: '', open_ask_time: '', open_time: '', open_pn_gm: '', open_pn_sm: '',
                  station: c.station, lc: lc, src: [src], time_src: c.time_src });
    } else if (c.type === 'closure') {
      var pend = open.filter(function (r) { return !r.close_time; });
      if (!pend.length) { pend = [{ date: c.date, train: c.train, dir: c.dir, ask_time: '', close_time: '', close_pn_sm: '', close_pn_gm: '', lv: '', open_ask_time: '', open_time: '', open_pn_gm: '', open_pn_sm: '', station: c.station, lc: lc, src: [], time_src: c.time_src }]; open = open.concat(pend); }
      pend.forEach(function (r) { r.close_time = c.time; r.close_pn_gm = c.gm_pn; if (!r.train && c.train) r.train = c.train; if (!r.dir && c.dir) r.dir = c.dir; r.src.push(src); });
    } else if (c.type === 'opening') {
      if (!open.length) open.push({ date: c.date, train: '', dir: '', ask_time: '', close_time: '', close_pn_sm: '', close_pn_gm: '', lv: '', open_ask_time: '', open_time: '', open_pn_gm: '', open_pn_sm: '', station: c.station, lc: lc, src: [], time_src: c.time_src });
      open.forEach(function (r) { r.lv = c.lv || 'not said'; r.open_ask_time = c.time; r.open_time = c.time; r.open_pn_gm = c.gm_pn; r.open_pn_sm = c.sm_pn; r.src.push(src); });
      flush();
    }
  });
  flush();
  out.forEach(function (r, i) { r.key = r.date + '|' + (r.train || '-') + '|' + (r.close_time || r.ask_time || r.open_time || i); r.src = r.src.map(function (s) { return s.file_id; }).filter(function (v, j, a) { return a.indexOf(v) === j; }).join(','); });
  return out;
}

/** Register page: the gate list with the last check, and (for a gate + dates) the system's register and the checks made. */
function getPnRegister(token, lc, from, to) {
  need_(token);
  var checks = rows_(REGCHK), gates = rows_('Gates'), today = fmt_(new Date(), 'yyyy-MM-dd'), pnFrom = '2026-12-26';
  var due = gates.map(function (g) {
    var cs = checks.filter(function (c) { return String(c.lc) === String(g.lc_no) && c.status !== 'error'; });
    var last = cs.length ? cs.map(function (c) { return isoDay_(c.to); }).sort().pop() : '';
    var age = last ? Math.floor((new Date(today) - new Date(last)) / 86400000) : null;
    return { lc: String(g.lc_no), station: g.station, last_check_upto: last, days: age, due: last ? age >= 7 : true };
  });
  var x = { gates: due, free_key: !!props_().getProperty('GEMINI_FREE_KEY'), pn_from: pnFrom, tol: REG_TOL_MIN };
  if (lc && from && to) {
    from = isoDay_(from); to = isoDay_(to);
    x.register = pnRegister_(lc, from, to);
    x.checks = checks.filter(function (c) { return String(c.lc) === String(lc) && !(isoDay_(c.to) < from || isoDay_(c.from) > to); }).reverse();
    var ids = x.checks.map(function (c) { return c.check_id; });
    x.items = rows_(REGROW).filter(function (r) { return ids.indexOf(r.check_id) >= 0; });
  }
  return x;
}

function regFolder_(checkId) {
  var root = DriveApp.getFolderById(meta_().data_folder_id), it = root.getFoldersByName('register_photos');
  var f = it.hasNext() ? it.next() : root.createFolder('register_photos');
  var it2 = f.getFoldersByName(checkId); return it2.hasNext() ? it2.next() : f.createFolder(checkId);
}
/** Start a register check for a gate and dates. */
function startRegCheck(token, lc, from, to, note) {
  var u = need_(token);
  from = isoDay_(from); to = isoDay_(to);
  if (!lc || !/^\d{4}-\d{2}-\d{2}$/.test(from) || !/^\d{4}-\d{2}-\d{2}$/.test(to) || from > to) throw new Error('Choose the gate and the dates.');
  var g = rows_('Gates').filter(function (x) { return String(x.lc_no) === String(lc); })[0];
  var id = 'R' + Date.now();
  appendMap_(tab_(REGCHK, REGCHK_HDR), { check_id: id, lc: lc, station: g ? g.station : '', from: from, to: to, at: now_(), by_name: u.name, by_designation: u.designation, by_email: u.email,
                                          photos: '[]', pages_read: 0, status: 'photos', note: String(note || '') });
  return { check_id: id };
}
function regCheck_(id) {
  var sh = sheet_(REGCHK), v = sh.getDataRange().getDisplayValues(), h = v[0];
  for (var i = 1; i < v.length; i++) if (v[i][h.indexOf('check_id')] === id) { var o = { _row: i + 1, _sh: sh }; h.forEach(function (k, j) { o[k] = v[i][j]; }); return o; }
  throw new Error('Register check not found.');
}
function setRegCheck_(c, obj) { var col = colMap_(c._sh); Object.keys(obj).forEach(function (k) { c._sh.getRange(c._row, col(k)).setValue(obj[k]); c[k] = obj[k]; }); }

/** Upload one photo (data URL, already reduced in the browser) of a register page. */
function uploadRegPhoto(token, id, name, dataUrl) {
  need_(token);
  var c = regCheck_(id), m = String(dataUrl || '').match(/^data:(image\/[a-z]+);base64,(.+)$/);
  if (!m) throw new Error('Not a photo.');
  var blob = Utilities.newBlob(Utilities.base64Decode(m[2]), m[1], String(name || 'page.jpg'));
  var f = regFolder_(id).createFile(blob), ph = JSON.parse(c.photos || '[]'); ph.push({ id: f.getId(), name: blob.getName(), read: false });
  setRegCheck_(c, { photos: JSON.stringify(ph) });
  return { file_id: f.getId(), photos: ph.length };
}

var REG_PROMPT = 'This is a photo of a page of the Level Crossing gate register kept by the gateman (Indian Railways). The printed table has these columns:\n' +
  '(1) Date, (2) Train No. (Up/Dn), Closing: (3) time asked by SM, (4) closing time, Private Nos: (5) SM, (6) Gateman, (7) Whether LV indicator is verified (Yes/No), ' +
  'Opening: (8) time asked by Gateman, (9) opening time, Private Nos: (10) Gateman, (11) SM, (12) Signature of Gateman.\n' +
  'Read every handwritten row exactly as written; never guess. Return JSON only: {"rows":[{"row":1,"date":"dd-mm-yyyy or as written","train":"","dir":"UP|DN|","ask_time":"HH:MM 24h","close_time":"","close_pn_sm":"","close_pn_gm":"",' +
  '"lv":"Yes|No|","open_ask_time":"","open_time":"","open_pn_gm":"","open_pn_sm":"","signed":true,"unsure":["names of fields you could not read with certainty"]}],"page_note":"anything unusual: blank page, struck-out rows, not this register"}.\n' +
  'A ditto mark (") or a bracket covering several rows means the same value as the row above. Write 12-hour times as 24-hour if AM/PM or the sequence makes it clear; otherwise copy them. Leave a field empty if blank.';

/** Read one uploaded page with the FREE Gemini key and store its rows (compared later). */
function readRegPhoto(token, id, fileId) {
  need_(token);
  var key = props_().getProperty('GEMINI_FREE_KEY');
  if (!key) throw new Error('The free AI key is not set yet. The super-admin sets it in Settings. The photo is saved and will be read then.');
  var c = regCheck_(id), file = DriveApp.getFileById(fileId), blob = file.getBlob();
  var models = String(props_().getProperty('GEMINI_FREE_MODEL') || 'gemini-3.5-flash,gemini-3-flash,gemini-2.5-flash').split(','), res = null, last = '';
  for (var i = 0; i < models.length && !res; i++) {
    var r = UrlFetchApp.fetch('https://generativelanguage.googleapis.com/v1beta/models/' + models[i].trim() + ':generateContent', {
      method: 'post', contentType: 'application/json', muteHttpExceptions: true, headers: { 'x-goog-api-key': key },
      payload: JSON.stringify({ contents: [{ parts: [{ text: REG_PROMPT }, { inline_data: { mime_type: blob.getContentType(), data: Utilities.base64Encode(blob.getBytes()) } }] }],
                                generationConfig: { responseMimeType: 'application/json', temperature: 0 } }) });
    var code = r.getResponseCode();
    if (code === 200) res = JSON.parse(r.getContentText());
    else if (code === 429) throw new Error('The free AI allowance for today is used up. The photo is saved; press "Read pages" again tomorrow.');
    else last = code + ' ' + r.getContentText().slice(0, 200);
  }
  if (!res) throw new Error('The AI could not read the page (' + last + ').');
  var txt = ((res.candidates || [])[0] || {}).content; txt = txt && txt.parts ? txt.parts.map(function (p) { return p.text || ''; }).join('') : '';
  var data; try { data = JSON.parse(txt.replace(/^```json|```$/g, '')); } catch (e) { throw new Error('The AI answer could not be understood. Try the page again.'); }
  var ph = JSON.parse(c.photos || '[]');
  ph.forEach(function (p) { if (p.id === fileId) { p.read = true; p.rows = (data.rows || []).length; p.note = data.page_note || ''; } });
  var rr = tab_('RegRead', ['check_id', 'photo', 'at', 'rows', 'note']), rv = rr.getDataRange().getValues();
  for (var k = rv.length - 1; k >= 1; k--) if (rv[k][1] === fileId) rr.deleteRow(k + 1);   // a page read again replaces its old reading
  rr.appendRow([id, fileId, now_(), JSON.stringify(data.rows || []), data.page_note || '']);
  setRegCheck_(c, { photos: JSON.stringify(ph), pages_read: ph.filter(function (p) { return p.read; }).length });
  return { rows: (data.rows || []).length, note: data.page_note || '' };
}

function regDate_(s, from, to) {   // register date as written -> yyyy-mm-dd within the checked range
  var m = String(s || '').match(/(\d{1,2})\D+(\d{1,2})(?:\D+(\d{2,4}))?/); if (!m) return '';
  var y = m[3] ? (m[3].length === 2 ? '20' + m[3] : m[3]) : from.slice(0, 4);
  var iso = y + '-' + ('0' + m[2]).slice(-2) + '-' + ('0' + m[1]).slice(-2);
  return iso;
}
/** Compare everything read for a check with the system's register; writes one item per difference (decisions already made are kept). */
function compareRegCheck(token, id) {
  need_(token);
  var c = regCheck_(id), ph = JSON.parse(c.photos || '[]'), reg = [];
  var read = {}; rows_('RegRead').forEach(function (r) { if (r.check_id === id) read[r.photo] = r.rows; });
  ph.forEach(function (p, pi) {
    var raw = read[p.id]; if (!raw) return;
    try { JSON.parse(raw).forEach(function (r) { r._photo = p.id; r._page = pi + 1; reg.push(r); }); } catch (e) {}
  });
  var lastDate = '';
  reg.forEach(function (r) { var d = regDate_(r.date, c.from, c.to); if (d) lastDate = d; r._date = d || lastDate; r._train = digits_(r.train); });
  var rec = pnRegister_(c.lc, c.from, c.to), used = {}, items = [];
  function item(o) { items.push(o); }
  reg.forEach(function (r) {
    if (r._date && (r._date < c.from || r._date > c.to)) return;   // outside the checked dates
    var best = null, bestScore = 1e9;
    rec.forEach(function (x, i) {
      if (used[i] || x.date !== r._date) return;
      var score = 1e6;
      if (r._train && digits_(x.train) === r._train) score = 0;
      else { var a = mins_(r.close_time || r.ask_time), b = mins_(x.close_time || x.ask_time); if (a !== null && b !== null && Math.abs(a - b) <= 20) score = 100 + Math.abs(a - b); }
      if (score < bestScore) { bestScore = score; best = i; }
    });
    var unsure = r.unsure || [];
    if (best === null || bestScore >= 1e6) {
      item({ date: r._date, train: r.train, result: 'In register, not heard', column: '', register: [r.train, r.dir, r.close_time].filter(String).join(' '), recording: '',
             detail: 'Row ' + (r.row || '') + ' on page ' + r._page + ' has no matching call in the recordings (the clip may be missing).', photo: r._photo, conf: unsure.length ? 'check' : '' });
      return;
    }
    used[best] = 1; var x = rec[best];
    REG_COLS.forEach(function (k) {
      if (k === 'date') return;
      var a = r[k] == null ? '' : String(r[k]).trim(), b = x[k] == null ? '' : String(x[k]).trim(), bad = false, why = '';
      if (/time/.test(k)) { var ma = mins_(a), mb = mins_(b); if (ma !== null && mb !== null && Math.abs(ma - mb) > REG_TOL_MIN) { bad = true; why = Math.abs(ma - mb) + ' min apart'; } if (!a && mb !== null) { bad = true; why = 'blank in register'; } }
      else if (/pn|train/.test(k)) { var da = digits_(a), db = digits_(b); if (da && db && da !== db) { bad = true; why = 'different number'; } if (!da && db) { bad = true; why = 'blank in register'; } }
      else if (k === 'lv') { if (/^y/i.test(a) && b && !/^yes/i.test(b)) { bad = true; why = 'register says Yes; on the recording the gateman did not confirm that all trains passed'; } if (!a && b) { bad = true; why = 'blank in register'; } }
      else if (k === 'dir') { if (a && b && a.toUpperCase().slice(0, 2) !== b.toUpperCase().slice(0, 2)) { bad = true; why = 'different line'; } }
      if (bad) item({ date: x.date, train: x.train || r.train, result: 'Differs', column: REG_COL_NAME[k], register: a || '(blank)', recording: b, detail: why, photo: r._photo,
                      conf: unsure.indexOf(k) >= 0 ? 'check' : '' });
    });
    if (r.signed === false) item({ date: x.date, train: x.train, result: 'Differs', column: 'Signature of Gateman (12)', register: '(not signed)', recording: '', detail: 'row not signed', photo: r._photo, conf: '' });
  });
  rec.forEach(function (x, i) {
    if (used[i]) return;
    item({ date: x.date, train: x.train, result: 'Heard, not in register', column: '', register: '', recording: [x.train, x.dir, x.close_time || x.ask_time].filter(String).join(' '),
           detail: 'Closure / opening heard on the recordings but no row in the register photos.', photo: '', conf: '' });
  });
  // keep earlier decisions on the same item
  var sh = tab_(REGROW, REGROW_HDR), all = rows_(REGROW), old = {}, keep = [];
  all.forEach(function (r) { if (r.check_id === id) old[r.item] = r; else keep.push(r); });
  items.forEach(function (it) {
    it.check_id = id; it.item = [it.date, it.train || '-', it.result, it.column].join('|');
    var o = old[it.item]; ['decision', 'reason', 'by_name', 'by_designation', 'by_email', 'decided_at', 'history'].forEach(function (k) { it[k] = o ? o[k] : ''; });
  });
  Object.keys(old).forEach(function (k) { var o = old[k]; if (o.result === 'Manual' || (o.decision && !items.some(function (it) { return it.item === k; }))) items.push(o); });
  var hdr = REGROW_HDR, out = keep.concat(items).map(function (r) { return hdr.map(function (k) { return r[k] == null ? '' : r[k]; }); });
  sh.getRange(2, 1, Math.max(sh.getLastRow() - 1, 1), hdr.length).clearContent();
  if (out.length) sh.getRange(2, 1, out.length, hdr.length).setValues(out);
  setRegCheck_(c, { status: 'compared' });
  return { items: items.length, register_rows: reg.length, recorded_rows: rec.length };
}

/** Reviewer decision on one difference: confirmed / rejected (a decision is changed only by someone else, with a reason). */
function decideRegItem(token, id, item, decision, reason) {
  var u = need_(token); reason = String(reason || '').trim();
  if (['confirmed', 'rejected'].indexOf(decision) < 0) throw new Error('Choose confirm or reject.');
  if (decision === 'rejected' && reason.length < 3) throw new Error('Give the reason.');
  var sh = sheet_(REGROW), v = sh.getDataRange().getDisplayValues(), h = v[0], col = colMap_(sh), row = -1;
  for (var i = 1; i < v.length; i++) if (v[i][h.indexOf('check_id')] === id && v[i][h.indexOf('item')] === item) row = i + 1;
  if (row < 0) throw new Error('Item not found. Open the check again.');
  var prev = v[row - 1][h.indexOf('decision')], by = v[row - 1][h.indexOf('by_email')];
  if (prev && by === u.email) throw new Error('You already decided this item; another reviewer can override it with a reason.');
  if (prev && reason.length < 5) throw new Error('This item was already decided. Give the reason for the override.');
  var hist = v[row - 1][h.indexOf('history')]; hist = (hist ? hist + ' | ' : '') + (prev ? prev + ' by ' + v[row - 1][h.indexOf('by_name')] + ' -> ' : '') + decision + ' by ' + u.name + ' ' + now_();
  [['decision', decision], ['reason', reason], ['by_name', u.name], ['by_designation', u.designation], ['by_email', u.email], ['decided_at', now_()], ['history', hist]].forEach(function (p) { sh.getRange(row, col(p[0])).setValue(p[1]); });
  return { ok: true };
}
/** Reviewer adds a difference by hand (e.g. a page the AI could not read). */
function addRegItem(token, id, date, train, column, register, recording, detail) {
  var u = need_(token); regCheck_(id);
  if (!date || !column) throw new Error('Give the date and the column.');
  var it = { check_id: id, date: isoDay_(date), train: train || '', result: 'Manual', column: column, register: register || '', recording: recording || '', detail: detail || '', photo: '', conf: '',
             decision: 'confirmed', reason: 'entered by reviewer', by_name: u.name, by_designation: u.designation, by_email: u.email, decided_at: now_(), history: 'entered by ' + u.name + ' ' + now_() };
  it.item = [it.date, it.train || '-', 'Manual', column, Date.now()].join('|');
  appendMap_(tab_(REGROW, REGROW_HDR), it); return { ok: true };
}
/** Register exceptions report (portal only): confirmed differences in a date range. */
function getRegExceptions(token, from, to) {
  need_(token); from = isoDay_(from); to = isoDay_(to);
  var checks = {}; rows_(REGCHK).forEach(function (c) { checks[c.check_id] = c; });
  return rows_(REGROW).filter(function (r) { return r.decision === 'confirmed' && r.date >= from && r.date <= to; }).map(function (r) {
    var c = checks[r.check_id] || {}; r.lc = c.lc; r.station = c.station; r.checked_by = c.by_name; r.checked_at = c.at; return r; })
    .sort(function (a, b) { return a.date < b.date ? 1 : a.date > b.date ? -1 : (a.station < b.station ? -1 : 1); });
}
function getRegPhoto(token, fileId) {
  need_(token); var b = DriveApp.getFileById(fileId).getBlob();
  return 'data:' + b.getContentType() + ';base64,' + Utilities.base64Encode(b.getBytes());
}
/** Super-admin: the free Gemini key used only for reading register photos (never shown back). */
function setFreeAiKey(token, key) {
  var u = need_(token, 'super'); key = String(key || '').trim();
  if (!key) { props_().deleteProperty('GEMINI_FREE_KEY'); return { set: false }; }
  if (!/^[A-Za-z0-9_\-.]{30,200}$/.test(key)) throw new Error('That does not look like a Gemini API key.');
  props_().setProperty('GEMINI_FREE_KEY', key);
  logLogin_('free AI key set', u.email, u.name, 'register-photo reading key changed', '');
  return { set: true };
}
