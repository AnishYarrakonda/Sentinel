/**
 * Claude control: the part that runs in Google.
 *
 * It reads and writes one Google Sheet, the one it is attached to. The page
 * (index.html) calls the functions here whose names don't end in "_".
 * It can't reach a Claude. Each Claude reads the sheet by itself, later.
 * It never controls a drone, fan, servo or motor.
 */

const CLAUDES = ['Vedhanth', 'Anish', 'Shreyas'];
const KINDS = ['PAUSE', 'RESUME', 'PRIORITY', 'ORDER'];
const TABS = {
  Claudes: ['Claude', 'State', 'Doing now', 'Link', 'Last report (Pacific)', '5-hour used',
    'Weekly used', 'Usage checked (Pacific)', 'How we know'],
  Orders: ['ID', 'Time (Pacific)', 'From', 'For', 'Kind', 'Text', 'Seen by, time', 'Result', 'Done, time'],
  Jobs: ['Order', 'TD number', 'Job', 'Whose Claude', 'State'],
  Questions: ['ID', 'TD number', 'Question', 'Suggested answer', 'For', 'Answer', 'Answered by', 'Time'],
};
const TAKEN_BACK = 'Taken back by ';
const MAX_TEXT = 1000;
const MAX_SETTINGS = 4000;
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/* ---------- The one place that opens the sheet ---------- */

/**
 * We ask only for permission to this one sheet. Google's guide says this call
 * works in a window opened from the sheet's menu, but isn't available in a web
 * page, so doGet may not work. If it fails, the page says so. Don't add a
 * bigger permission to get around it: ask the team first.
 */
function openSheet_() {
  let book = null;
  let why = '';
  try {
    book = SpreadsheetApp.getActiveSpreadsheet();
  } catch (e) {
    why = ' Google said: ' + e.message;
  }
  if (!book) {
    const error = new Error("This page can't reach its sheet with the small permission it has." + why);
    error.code = 'NO_SHEET';
    throw error;
  }
  return book;
}

/* ---------- What the page can call ---------- */

/** Google runs this when somebody opens the sheet. It only adds a menu. */
function onOpen() {
  SpreadsheetApp.getUi().createMenu('Claude control').addItem('Open', 'openPage').addToUi();
}

/** The menu's "Open": the same page, in a window on top of the sheet. */
function openPage() {
  const page = HtmlService.createHtmlOutputFromFile('index').setWidth(1000).setHeight(620);
  SpreadsheetApp.getUi().showModalDialog(page, 'Claude control');
}

/** The same page as a web page with its own link. */
function doGet() {
  return HtmlService.createHtmlOutputFromFile('index')
    .setTitle('Claude control')
    .addMetaTag('viewport', 'width=device-width, initial-scale=1');
}

/** Run once by a person, from the script editor. Adds what is missing and never erases a row. */
function setup() {
  return locked_(function () {
    const book = openSheet_();
    const did = [];
    const isNew = Object.keys(TABS).every(function (name) { return !book.getSheetByName(name); });
    if (isNew && book.getSpreadsheetTimeZone() !== 'America/Los_Angeles') {
      book.setSpreadsheetTimeZone('America/Los_Angeles');
      did.push('Set the sheet to Pacific time');
    }
    Object.keys(TABS).forEach(function (name) {
      let sheet = book.getSheetByName(name);
      if (!sheet) {
        sheet = book.insertSheet(name);
        did.push('Made the tab ' + name);
      }
      const width = sheet.getLastColumn();
      const have = width ? sheet.getRange(1, 1, 1, width).getDisplayValues()[0].map(trim_) : [];
      if (sheet.getLastRow() > 1 && !have.some(function (h) { return TABS[name].indexOf(h) >= 0; })) {
        fail_('The tab ' + name + ' has rows but no headings in row 1. Nothing in it was changed. Fix it by hand.');
      }
      const missing = TABS[name].filter(function (h) { return have.indexOf(h) < 0; });
      if (missing.length) {
        if (sheet.getMaxColumns() < width + missing.length) {
          sheet.insertColumnsAfter(sheet.getMaxColumns(), width + missing.length - sheet.getMaxColumns());
        }
        sheet.getRange(1, width + 1, 1, missing.length).setValues([missing.map(asText_)]).setFontWeight('bold');
        sheet.setFrozenRows(1);
        if (width) did.push('Added to ' + name + ': ' + missing.join(', '));
      }
    });
    const claudes = readTab_(book, 'Claudes');
    const absent = CLAUDES.filter(function (who) {
      return !claudes.rows.some(function (r) { return whichClaude_(r.Claude) === who; });
    });
    if (absent.length) {
      addRows_(claudes, absent.map(function (who) { return { Claude: who }; }));
      did.push('Added a row for: ' + absent.join(', '));
    }
    const words = did.length ? did.join('. ') + '.' : 'Everything was already there. Nothing was changed.';
    console.log(words);
    return words;
  });
}

/** Everything the page shows, in one call. */
function getState() {
  try {
    return { ok: true, state: readAll_(openSheet_()) };
  } catch (e) {
    return { ok: false, error: e.message, code: e.code || 'ERROR' };
  }
}

/**
 * Save an order. `id` is made by the page, so pressing "Try again" after a
 * lost answer can't save the same order twice. "all" becomes one row per Claude.
 */
function sendOrder(id, forWhom, kind, text, from) {
  return reply_(function (book) {
    if (!/^[a-z0-9]{6,20}$/.test(String(id))) fail_('The order has no proper ID. Load the page again.');
    if (KINDS.indexOf(kind) < 0) fail_('That kind of order is not known.');
    const names = forWhom === 'all' ? CLAUDES : CLAUDES.filter(function (c) { return c === forWhom; });
    if (!names.length) fail_('Choose which Claude the order is for.');
    const who = firstName_(from);
    let words = cleanText_(text);
    if (kind === 'PAUSE') words = 'Finish the current small step, push it, start nothing new.';
    if (kind === 'RESUME') words = 'Carry on.';
    if (!words) fail_('The order is empty.');
    const orders = readTab_(book, 'Orders');
    const rows = [];
    names.forEach(function (name) {
      const rowId = 'O-' + id + '-' + name;
      if (orders.rows.some(function (r) { return r.ID === rowId; })) return;
      if ((kind === 'PAUSE' || kind === 'RESUME') && alreadyAsked_(orders.rows, name, kind)) return;
      rows.push({ 'ID': rowId, 'Time (Pacific)': pacific_(new Date()), 'From': who, 'For': name, 'Kind': kind, 'Text': words });
    });
    if (rows.length) addRows_(orders, rows);
  });
}

/** Take back orders that no Claude has seen. The row stays, marked as taken back. */
function takeBack(ids, from) {
  return reply_(function (book) {
    const who = firstName_(from);
    const orders = readTab_(book, 'Orders');
    const rows = ids.map(function (id) { return findRow_(orders, 'ID', id, 'order'); });
    const open = rows.filter(function (r) { return !r['Seen by, time'] && !r['Done, time'] && !r.Result; });
    const before = rows.filter(function (r) { return r.Result.indexOf(TAKEN_BACK) === 0; });
    if (!open.length && !before.length) fail_("Too late to take it back. A Claude has already seen it. Send a new order instead.");
    open.forEach(function (r) {
      write_(orders, r, { 'Result': TAKEN_BACK + who, 'Done, time': pacific_(new Date()) });
    });
  });
}

/** Save an answer. `was` is the answer the person was looking at, so nobody overwrites a newer one. */
function answerQuestion(id, answer, was, from) {
  return reply_(function (book) {
    const who = firstName_(from);
    const words = cleanText_(answer);
    if (!words) fail_('The answer is empty.');
    const questions = readTab_(book, 'Questions');
    const row = findRow_(questions, 'ID', id, 'question');
    if (row.Answer === words) return;
    if (row.Answer !== String(was || '')) {
      fail_((row['Answered by'] || 'Somebody') + ' answered this first: "' + row.Answer + '". Look at it, then change it if you still want to.');
    }
    write_(questions, row, { 'Answer': words, 'Answered by': who, 'Time': pacific_(new Date()) });
  });
}

/** Put one job right before another. An empty `before` means last. */
function moveJob(td, before) {
  return reply_(function (book) {
    const jobs = readTab_(book, 'Jobs');
    const row = findRow_(jobs, 'TD number', td, 'job');
    if (before) findRow_(jobs, 'TD number', before, 'job');
    if (before === td) return;
    const list = sortJobs_(jobs.rows).filter(function (r) { return r !== row; });
    const at = before ? list.findIndex(function (r) { return r['TD number'] === before; }) : list.length;
    list.splice(at, 0, row);
    list.forEach(function (r, i) {
      if (r.Order !== String(i + 1)) write_(jobs, r, { 'Order': i + 1 });
    });
  });
}

function assignJob(td, claude, was) {
  return reply_(function (book) {
    if (CLAUDES.indexOf(claude) < 0) fail_('Choose which Claude does the job.');
    const jobs = readTab_(book, 'Jobs');
    const row = findRow_(jobs, 'TD number', td, 'job');
    const now = whichClaude_(row['Whose Claude']);
    if (now === claude) return;
    if (now !== String(was || '')) fail_('Somebody else just gave this job to ' + (now ? now + "'s Claude" : 'nobody') + '. Look at it, then choose again.');
    write_(jobs, row, { 'Whose Claude': claude });
  });
}

/** Usage is only what a person typed. An empty box is saved as Unknown, never as a guess. */
function setUsage(claude, fiveHour, weekly, how, from) {
  return reply_(function (book) {
    const who = firstName_(from);
    const five = percentIn_(fiveHour);
    const week = percentIn_(weekly);
    if (five === null && week === null) fail_('Type at least one number.');
    const claudes = readTab_(book, 'Claudes');
    const row = findClaude_(claudes, claude);
    write_(claudes, row, {
      '5-hour used': five === null ? 'Unknown' : five + '%',
      'Weekly used': week === null ? 'Unknown' : week + '%',
      'Usage checked (Pacific)': pacific_(new Date()),
      'How we know': 'Typed by ' + who + (cleanText_(how) ? ': ' + cleanText_(how) : ''),
    });
  });
}

/** Each Google account has its own settings. They hold a first name and choices, never an email. */
function saveSettings(json) {
  try {
    const settings = JSON.parse(String(json));
    if (!settings || typeof settings !== 'object' || Array.isArray(settings)) fail_('Those settings are broken.');
    if (settings.name) settings.name = firstName_(settings.name);
    const text = JSON.stringify(settings);
    if (text.length > MAX_SETTINGS) fail_('Those settings are too long to save.');
    PropertiesService.getUserProperties().setProperty('settings', text);
    return { ok: true };
  } catch (e) {
    return { ok: false, error: e.message, code: e.code || 'ERROR' };
  }
}

/* ---------- Reading ---------- */

/** Makes one change with the lock held, then reads everything back for the page. */
function reply_(change) {
  try {
    const state = locked_(function () {
      const book = openSheet_();
      change(book);
      SpreadsheetApp.flush();
      return readAll_(book);
    });
    return { ok: true, state: state };
  } catch (e) {
    return { ok: false, error: e.message, code: e.code || 'ERROR' };
  }
}

function readAll_(book) {
  const problems = [];
  const tabs = {};
  Object.keys(TABS).forEach(function (name) {
    try {
      tabs[name] = readTab_(book, name);
    } catch (e) {
      if (!e.code) throw e;
      problems.push(e.message);
      tabs[name] = { rows: [] };
    }
  });
  const now = Date.now();
  const time = function (text) { return toTime_(text, now); };

  const claudes = CLAUDES.map(function (who) {
    const mine = tabs.Claudes.rows.filter(function (r) { return whichClaude_(r.Claude) === who; });
    if (mine.length > 1) problems.push('Claudes has ' + mine.length + ' rows for ' + who + '. Only the first one is shown.');
    const r = mine[0] || {};
    return {
      name: who, state: whichState_(r.State), doing: r['Doing now'] || '', link: r.Link || '',
      report: time(r['Last report (Pacific)']), reportText: r['Last report (Pacific)'] || '',
      fiveHour: percentOut_(r['5-hour used']), weekly: percentOut_(r['Weekly used']),
      checked: time(r['Usage checked (Pacific)']), checkedText: r['Usage checked (Pacific)'] || '',
      how: r['How we know'] || '',
    };
  });
  tabs.Claudes.rows.forEach(function (r) {
    if (!whichClaude_(r.Claude)) problems.push('Claudes row ' + r._row + ' names no Claude we know, so it is not shown.');
  });

  const orders = withIds_(tabs.Orders, 'Orders', 'ID', problems).filter(function (r) {
    if (whichClaude_(r.For) && KINDS.indexOf(r.Kind) >= 0) return true;
    problems.push('Orders row ' + r._row + ' has a Claude or a kind we do not know, so it is not shown.');
    return false;
  }).map(function (r) {
    return {
      id: r.ID, time: time(r['Time (Pacific)']), timeText: r['Time (Pacific)'], from: r.From, for: whichClaude_(r.For),
      kind: r.Kind, text: r.Text, seen: r['Seen by, time'], seenAt: time(r['Seen by, time']), result: r.Result,
      done: r['Done, time'], doneAt: time(r['Done, time']), takenBack: r.Result.indexOf(TAKEN_BACK) === 0,
    };
  });
  /* Old finished orders are left out, so the page stays quick when the sheet gets long. */
  const shown = orders.filter(function (o, i) { return i >= orders.length - 200 || !o.done; });

  const jobs = sortJobs_(withIds_(tabs.Jobs, 'Jobs', 'TD number', problems)).map(function (r) {
    return { td: r['TD number'], job: r.Job, who: whichClaude_(r['Whose Claude']), whoText: r['Whose Claude'], state: r.State };
  });
  const questions = withIds_(tabs.Questions, 'Questions', 'ID', problems).map(function (r) {
    return {
      id: r.ID, td: r['TD number'], question: r.Question, suggested: r['Suggested answer'], for: r.For,
      answer: r.Answer, by: r['Answered by'], time: time(r.Time), timeText: r.Time,
    };
  });
  return {
    now: now, claudes: claudes, orders: shown, older: orders.length - shown.length,
    jobs: jobs, questions: questions, problems: problems, settings: readSettings_(),
  };
}

function readSettings_() {
  try {
    return JSON.parse(PropertiesService.getUserProperties().getProperty('settings') || '{}');
  } catch (e) {
    return {};
  }
}

/** Reads a tab by its headings, so moving a column doesn't break anything. Every cell comes back as text. */
function readTab_(book, name) {
  const sheet = book.getSheetByName(name);
  if (!sheet) fail_('The tab ' + name + ' is missing. Run setup() to make it again.');
  const range = sheet.getDataRange();
  const shown = range.getDisplayValues();
  const raw = range.getValues();
  const head = shown[0].map(trim_);
  const columns = {};
  const missing = [];
  TABS[name].forEach(function (h) {
    const i = head.indexOf(h);
    if (i < 0) missing.push(h); else columns[h] = i;
  });
  if (missing.length) fail_('The tab ' + name + ' has lost a heading: ' + missing.join(', ') + '. Put it back in row 1, or run setup().');
  const rows = [];
  for (let i = 1; i < shown.length; i++) {
    const row = { _row: i + 1 };
    let any = false;
    TABS[name].forEach(function (h) {
      const value = raw[i][columns[h]];
      row[h] = isDate_(value) ? pacific_(value) : trim_(shown[i][columns[h]]);
      if (row[h]) any = true;
    });
    if (any) rows.push(row);
  }
  return { name: name, sheet: sheet, columns: columns, width: head.length, rows: rows };
}

/** Leaves out rows with no ID and repeats of one, and says which. */
function withIds_(tab, name, key, problems) {
  const seen = {};
  return tab.rows.filter(function (r) {
    const id = r[key];
    if (!id) problems.push(name + ' row ' + r._row + ' has no ' + key + ', so it is not shown.');
    else if (seen['x' + id]) problems.push(name + ' row ' + r._row + ' repeats ' + id + ', so it is not shown.');
    else { seen['x' + id] = true; return true; }
    return false;
  });
}

function findRow_(tab, key, id, what) {
  const found = tab.rows.filter(function (r) { return r[key] === id; });
  if (!found.length) fail_('That ' + what + ' is not in the sheet any more. Read the sheet again.');
  if (found.length > 1) fail_('The sheet has ' + id + ' twice. Fix that in the sheet first. Nothing was saved.');
  return found[0];
}

function findClaude_(tab, who) {
  const row = tab.rows.filter(function (r) { return whichClaude_(r.Claude) === who; })[0];
  if (CLAUDES.indexOf(who) < 0 || !row) fail_('That Claude has no row in the sheet. Run setup().');
  return row;
}

/** Jobs without a number go last. Equal numbers keep the sheet's own order. */
function sortJobs_(rows) {
  const number = function (r) { return /^\d+(\.\d+)?$/.test(r.Order) ? Number(r.Order) : Infinity; };
  return rows.slice().sort(function (a, b) {
    const x = number(a), y = number(b);
    return x === y ? a._row - b._row : x < y ? -1 : 1;
  });
}

/** True if this Claude's newest pause or resume is the same kind and still unseen. */
function alreadyAsked_(rows, name, kind) {
  const asks = rows.filter(function (r) {
    return whichClaude_(r.For) === name && (r.Kind === 'PAUSE' || r.Kind === 'RESUME') && r.Result.indexOf(TAKEN_BACK) !== 0;
  });
  const last = asks[asks.length - 1];
  return Boolean(last && last.Kind === kind && !last['Seen by, time'] && !last['Done, time']);
}

/* ---------- Writing ---------- */

/** One writer at a time, so two people can't overwrite each other. */
function locked_(work) {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(15000)) {
    const error = new Error('Somebody else is saving right now. Try again in a moment.');
    error.code = 'BUSY';
    throw error;
  }
  try {
    const result = work();
    SpreadsheetApp.flush();
    return result;
  } finally {
    lock.releaseLock();
  }
}

/** A leading ' tells Sheets "this is text", so "=..." can't run and "1/2" stays as typed. */
function asText_(value) {
  return typeof value === 'number' ? value : "'" + String(value);
}

function write_(tab, row, values) {
  Object.keys(values).forEach(function (h) {
    tab.sheet.getRange(row._row, tab.columns[h] + 1).setValue(asText_(values[h]));
  });
}

function addRows_(tab, list) {
  const start = tab.sheet.getLastRow() + 1;
  const short = start + list.length - 1 - tab.sheet.getMaxRows();
  if (short > 0) tab.sheet.insertRowsAfter(tab.sheet.getMaxRows(), short);
  const grid = list.map(function (values) {
    const line = new Array(tab.width).fill('');
    Object.keys(values).forEach(function (h) { line[tab.columns[h]] = asText_(values[h]); });
    return line;
  });
  tab.sheet.getRange(start, 1, grid.length, tab.width).setValues(grid);
}

/* ---------- Small helpers ---------- */

function fail_(message) {
  const error = new Error(message);
  error.code = 'SAY';
  throw error;
}

function trim_(value) { return String(value === null || value === undefined ? '' : value).trim(); }

function isDate_(value) { return Object.prototype.toString.call(value) === '[object Date]'; }

function cleanText_(value) {
  const text = trim_(value);
  if (text.length > MAX_TEXT) fail_('That is too long. The most is ' + MAX_TEXT + ' letters.');
  return text;
}

/** Keeps a first name only. Refuses anything that looks like an email. */
function firstName_(value) {
  const text = trim_(value);
  if (text.indexOf('@') >= 0) fail_('Type a first name, not an email.');
  const name = text.split(/\s+/)[0].slice(0, 20);
  if (!name) fail_('Say who you are first.');
  return name;
}

/** "Anish" or "Anish's Claude" gives "Anish". Anything else gives "". */
function whichClaude_(value) {
  const first = trim_(value).toLowerCase().replace(/[\u2019']s claude$/, '');
  return CLAUDES.filter(function (c) { return c.toLowerCase() === first; })[0] || '';
}

function whichState_(value) {
  const state = trim_(value).toLowerCase();
  return ['working', 'waiting', 'paused'].indexOf(state) >= 0 ? state : 'unknown';
}

function percentIn_(value) {
  const text = trim_(value).replace(/\s*%$/, '');
  if (!text) return null;
  if (!/^\d{1,3}(\.\d+)?$/.test(text) || Number(text) > 100) fail_('Usage has to be a number from 0 to 100.');
  return Number(text);
}

function percentOut_(value) {
  const text = trim_(value).replace(/\s*%$/, '');
  return /^\d{1,3}(\.\d+)?$/.test(text) && Number(text) <= 100 ? Number(text) : null;
}

/** "1 Jan 2027, 3:05 PM". The script runs in Pacific time (appsscript.json). */
function pacific_(date) {
  const h = date.getHours(), m = date.getMinutes();
  return date.getDate() + ' ' + MONTHS[date.getMonth()] + ' ' + date.getFullYear() + ', ' +
    (h % 12 || 12) + ':' + (m < 10 ? '0' : '') + m + ' ' + (h < 12 ? 'AM' : 'PM');
}

/**
 * Finds a date and time in a cell, also after a name ("Anish's Claude, 1 Jan 2027, 3:05 PM").
 * Gives null for a time without a year, or one more than 10 minutes ahead: we don't guess.
 */
function toTime_(text, now) {
  const s = trim_(text);
  let y, mo, d, clock;
  let m = s.match(/(\d{1,2}) ([A-Za-z]{3})[a-z]* (\d{4}),? +(.+)$/);
  if (m) { d = +m[1]; mo = MONTHS.map(function (x) { return x.toLowerCase(); }).indexOf(m[2].toLowerCase()); y = +m[3]; clock = m[4]; }
  else if ((m = s.match(/(\d{4})-(\d{2})-(\d{2})[ T]+(.+)$/))) { y = +m[1]; mo = +m[2] - 1; d = +m[3]; clock = m[4]; }
  else return null;
  const c = clock.match(/^(\d{1,2}):(\d{2})(?::\d{2})?\s*([AaPp])?/);
  if (!c || mo < 0 || mo > 11) return null;
  let h = +c[1];
  if (c[3]) { if (h < 1 || h > 12) return null; h = h % 12 + (c[3].toLowerCase() === 'p' ? 12 : 0); }
  const date = new Date(y, mo, d, h, +c[2]);
  if (h > 23 || +c[2] > 59 || date.getDate() !== d) return null;
  return date.getTime() > now + 10 * 60000 ? null : date.getTime();
}
