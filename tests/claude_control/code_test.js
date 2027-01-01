/* Runs the real claude_control/Code.gs on a pretend Google Sheet. Nothing here reaches Google. */
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { fakeGoogle } = require('./fake_google.js');

const ROOT = path.join(__dirname, '..', '..', 'claude_control');
const good = r => { assert.equal(r.ok, true, r.error); return r.state; };
const bad = (r, words) => { assert.equal(r.ok, false); assert.match(r.error, words); };
function ready() {
  const g = fakeGoogle(); g.api.setup();
  [['TD1', 'One', 'Anish'], ['TD2', 'Two', 'Vedhanth'], ['TD3', 'Three', '']].forEach(([td, job, who], i) =>
    [i + 1, td, job, who, 'Not started'].forEach((v, c) => g.put('Jobs', i + 2, c + 1, v)));
  ['Q1', 'TD1', 'Red or blue?', 'Blue', 'Vedhanth'].forEach((v, c) => g.put('Questions', 2, c + 1, v));
  return g;
}
const order = s => s.jobs.map(j => j.td).join(' ');

test('setup makes the tabs and three Claudes, and a second run changes nothing', () => {
  const g = fakeGoogle();
  assert.match(g.api.setup(), /Made the tab Claudes/);
  assert.deepEqual([...g.sheets.keys()], ['Claudes', 'Orders', 'Jobs', 'Questions']);
  assert.equal(g.log.zone, 'America/Los_Angeles');
  const before = JSON.stringify([...g.sheets.values()].map(s => s.grid));
  assert.match(g.api.setup(), /Nothing was changed/);
  assert.equal(JSON.stringify([...g.sheets.values()].map(s => s.grid)), before);
  assert.deepEqual(good(g.api.getState()).claudes.map(c => c.state), ['unknown', 'unknown', 'unknown']);
});

test('setup keeps rows that are there, adds a lost heading, and leaves the time zone alone', () => {
  const g = ready();
  g.log.zone = 'Europe/Paris';
  g.put('Jobs', 1, 5, ''); g.sheets.delete('Questions');
  bad(g.api.moveJob('TD1', ''), /lost a heading: State/);
  g.api.setup();
  assert.equal(order(good(g.api.getState())), 'TD1 TD2 TD3');
  assert.equal(g.log.zone, 'Europe/Paris');
});

test('setup refuses a tab with rows but none of our headings', () => {
  const g = fakeGoogle({ sheets: { Jobs: [['mine', 'too'], ['a', 'b']] } });
  assert.throws(() => g.api.setup(), /Nothing in it was changed/);
  assert.deepEqual(g.rows('Jobs'), [['a', 'b']]);
});

test('a missing tab is named, and the rest still works', () => {
  const g = ready(); g.sheets.delete('Jobs');
  const s = good(g.api.getState());
  assert.match(s.problems.join(), /The tab Jobs is missing/);
  assert.equal(s.questions.length, 1);
  good(g.api.sendOrder('aaaaaa1', 'Anish', 'ORDER', 'hello', 'Shreyas'));
  bad(g.api.moveJob('TD1', ''), /Jobs is missing/);
});

test('bad rows are left out and named', () => {
  const g = ready();
  g.put('Jobs', 5, 3, 'no number'); g.put('Jobs', 6, 2, 'TD1');
  g.put('Orders', 2, 1, 'O-x'); g.put('Orders', 2, 4, 'Somebody'); g.put('Orders', 2, 5, 'FLY');
  g.put('Claudes', 5, 1, 'Robot');
  const s = good(g.api.getState());
  assert.equal(order(s), 'TD1 TD2 TD3'); assert.equal(s.orders.length, 0);
  assert.equal(s.problems.length, 4, s.problems.join('\n'));
  bad(g.api.moveJob('TD1', ''), /twice/);
});

test('an order for all becomes three rows, and each Claude marks its own', () => {
  const g = ready();
  const s = good(g.api.sendOrder('abcdef1', 'all', 'ORDER', 'Use short words', 'Anish Lastname'));
  assert.deepEqual(s.orders.map(o => o.for), ['Vedhanth', 'Anish', 'Shreyas']);
  assert.ok(s.orders.every(o => o.from === 'Anish'), 'only the first name is kept');
  g.put('Orders', 3, 7, "Anish's Claude, " + g.api.pacific_(new Date()));
  const t = good(g.api.getState()).orders;
  assert.ok(t[1].seenAt); assert.equal(t[0].seen, ''); assert.equal(t[2].seen, '');
});

test('pressing Try again does not save an order twice', () => {
  const g = ready();
  for (let i = 0; i < 2; i++) good(g.api.sendOrder('abcdef1', 'all', 'ORDER', 'Once', 'Anish'));
  assert.equal(g.rows('Orders').length, 3);
});

test('a pause that is not seen yet never says paused', () => {
  const g = ready();
  g.put('Claudes', 3, 2, 'Working');
  const s = good(g.api.sendOrder('abcdef1', 'Anish', 'PAUSE', '', 'Shreyas'));
  assert.equal(s.claudes[1].state, 'working'); assert.equal(s.orders[0].seen, '');
  assert.equal(good(g.api.sendOrder('abcdef2', 'Anish', 'PAUSE', '', 'Shreyas')).orders.length, 1, 'no second unseen pause');
  assert.equal(good(g.api.sendOrder('abcdef3', 'Anish', 'RESUME', '', 'Shreyas')).orders.length, 2);
  assert.equal(good(g.api.sendOrder('abcdef4', 'Anish', 'PAUSE', '', 'Shreyas')).orders.length, 3);
});

test('an order can be taken back only before it is seen, and the row stays', () => {
  const g = ready();
  const ids = good(g.api.sendOrder('abcdef1', 'all', 'ORDER', 'Hi', 'Anish')).orders.map(o => o.id);
  g.put('Orders', 2, 7, "Vedhanth's Claude, now");
  bad(g.api.takeBack([ids[0]], 'Anish'), /already seen/);
  const s = good(g.api.takeBack(ids, 'Anish'));
  assert.deepEqual(s.orders.map(o => o.takenBack), [false, true, true]);
  good(g.api.takeBack([ids[1]], 'Anish'));
  bad(g.api.takeBack(['O-none'], 'Anish'), /not in the sheet any more/);
  good(g.api.sendOrder('abcdef2', 'Anish', 'PAUSE', '', 'Anish'));
  good(g.api.takeBack(['O-abcdef2-Anish'], 'Anish'));
  assert.equal(good(g.api.sendOrder('abcdef3', 'Anish', 'PAUSE', '', 'Anish')).orders.length, 5, 'a pause taken back does not block a new one');
});

test('"=" and "<script>" are saved as plain text', () => {
  const g = ready();
  const nasty = ['=IMPORTXML("x","y")', '<script>alert(1)</script>', '+1', "'quoted'", '1/2'];
  nasty.forEach((t, i) => good(g.api.sendOrder('nasty' + i + 'x', 'Anish', 'ORDER', t, 'Shreyas')));
  const s = good(g.api.answerQuestion('Q1', '=1+1', '', 'Shreyas'));
  assert.deepEqual(s.orders.map(o => o.text), nasty);
  assert.equal(s.questions[0].answer, '=1+1');
  assert.equal(good(g.api.setUsage('Anish', '1', '', '=2+2', '=Bob')).claudes[1].how, 'Typed by =Bob: =2+2');
  for (const sheet of g.sheets.values()) for (const row of sheet.grid) for (const c of row) assert.ok(!c || !c.formula);
});

test('two writes at once: the second waits its turn or says so, and nothing is lost', () => {
  const g = ready();
  let inside;
  g.log.whenLocked = () => { inside = g.api.moveJob('TD3', 'TD1'); };
  good(g.api.moveJob('TD1', ''));
  bad(inside, /Somebody else is saving/); assert.equal(inside.code, 'BUSY');
  assert.equal(order(good(g.api.moveJob('TD3', 'TD2'))), 'TD3 TD2 TD1');
  assert.equal(g.log.locked, false);
  bad(g.api.moveJob('TD9', ''), /not in the sheet/);
  assert.equal(g.log.locked, false, 'the lock is let go after an error');
});

test('two people answer the same question: the first answer stays', () => {
  const g = ready();
  good(g.api.answerQuestion('Q1', 'Blue', '', 'Vedhanth'));
  bad(g.api.answerQuestion('Q1', 'Red', '', 'Anish'), /Vedhanth answered this first: "Blue"/);
  good(g.api.answerQuestion('Q1', 'Blue', '', 'Anish'));
  assert.equal(good(g.api.answerQuestion('Q1', 'Red', 'Blue', 'Anish')).questions[0].by, 'Anish');
});

test('rows are found by ID, also after someone sorts the sheet or moves a column', () => {
  const g = ready(); const jobs = g.sheets.get('Jobs');
  jobs.grid = [jobs.grid[0], jobs.grid[3], jobs.grid[1], jobs.grid[2]].map(r => r.slice().reverse());
  const s = good(g.api.assignJob('TD3', 'Shreyas', ''));
  assert.equal(s.jobs.find(j => j.td === 'TD3').who, 'Shreyas'); assert.equal(order(s), 'TD1 TD2 TD3');
  bad(g.api.assignJob('TD3', 'Anish', ''), /just gave this job to Shreyas's Claude/);
});

test('jobs with equal, missing or wrong numbers still move', () => {
  const g = ready();
  g.put('Jobs', 2, 1, 'x'); g.put('Jobs', 3, 1, 2); g.put('Jobs', 4, 1, 2);
  assert.equal(order(good(g.api.getState())), 'TD2 TD3 TD1');
  assert.equal(order(good(g.api.moveJob('TD1', 'TD3'))), 'TD2 TD1 TD3');
  assert.deepEqual(g.rows('Jobs').map(r => r[0]), ['2', '1', '3']);
});

test('usage takes only numbers from 0 to 100, and an empty box becomes Unknown', () => {
  const g = ready();
  const c = good(g.api.setUsage('Shreyas', '', '40%', '', 'Shreyas')).claudes[2];
  assert.equal(c.fiveHour, null); assert.equal(c.weekly, 40); assert.ok(c.checked);
  for (const x of ['101', '-1', 'lots', '4e1']) bad(g.api.setUsage('Shreyas', x, '', '', 'Shreyas'), /0 to 100/);
  bad(g.api.setUsage('Shreyas', '', '', '', 'Shreyas'), /at least one/);
});

test('names: first name only, never an email', () => {
  const g = ready();
  bad(g.api.sendOrder('abcdef1', 'Anish', 'ORDER', 'x', 'someone@example.com'), /not an email/);
  bad(g.api.sendOrder('abcdef1', 'Anish', 'ORDER', 'x', ''), /who you are/);
  assert.equal(g.api.saveSettings(JSON.stringify({ name: 'a@b.c' })).ok, false);
  assert.equal(g.api.saveSettings(JSON.stringify({ name: 'Anish Lastname', theme: 'dark' })).ok, true);
  assert.deepEqual(good(g.api.getState()).settings, { name: 'Anish', theme: 'dark' });
  assert.equal(g.api.saveSettings('x'.repeat(10)).ok, false);
  assert.equal(g.api.saveSettings(JSON.stringify({ look: 'x'.repeat(5000) })).ok, false);
});

test('times are read in Pacific time, and never guessed', () => {
  const g = fakeGoogle(), t = s => g.api.toTime_(s, Date.UTC(2027, 0, 2));
  const at = Date.UTC(2027, 0, 1, 23, 5);
  for (const s of ['1 Jan 2027, 3:05 PM', 'Fri, 1 Jan 2027, 3:05 pm', "Anish's Claude, 1 Jan 2027, 3:05 PM", '2027-01-01 15:05']) assert.equal(t(s), at, s);
  for (const s of ['1 Jan, 3:05 PM', 'soon', '', '31 Feb 2026, 3:05 PM', '1 Jan 2027, 25:00', '5 Jan 2027, 3:05 PM']) assert.equal(t(s), null, s);
  const r = ready(); r.put('Claudes', 2, 5, new Date(Date.now() - 60000));
  assert.ok(good(r.api.getState()).claudes[0].report);
});

test('wrong kinds, names and empty or long orders are refused', () => {
  const g = ready();
  bad(g.api.sendOrder('abcdef1', 'Robot', 'ORDER', 'x', 'Anish'), /Choose which Claude/);
  bad(g.api.sendOrder('abcdef1', 'Anish', 'FLY', 'x', 'Anish'), /not known/);
  bad(g.api.sendOrder('abcdef1', 'Anish', 'ORDER', '  ', 'Anish'), /empty/);
  bad(g.api.sendOrder('abcdef1', 'Anish', 'ORDER', 'x'.repeat(1001), 'Anish'), /too long/);
  bad(g.api.sendOrder('=x', 'Anish', 'ORDER', 'x', 'Anish'), /proper ID/);
  assert.equal(g.rows('Orders').length, 0);
});

test('a long sheet: new rows are added at the end, and old finished orders are left out', () => {
  const g = ready(); g.sheets.get('Orders').maxRows = 2;
  for (let i = 0; i < 70; i++) good(g.api.sendOrder('long' + String(i).padStart(3, '0'), 'all', 'ORDER', 'x', 'Anish'));
  for (let r = 2; r < 12; r++) g.put('Orders', r, 9, '1 Jan 2027, 1:00 AM');
  const s = good(g.api.getState());
  assert.equal(g.rows('Orders').length, 210); assert.equal(s.older, 10); assert.equal(s.orders.length, 200);
});

test('if the small permission does not work, the page is told so', () => {
  for (const noSheet of [true, 'throws']) { const r = fakeGoogle({ noSheet }).api.getState(); bad(r, /can't reach its sheet/); assert.equal(r.code, 'NO_SHEET'); }
});

test('the menu in the sheet opens the same page in a window', () => {
  const g = fakeGoogle();
  g.api.onOpen();
  const [menu] = g.log.menus;
  assert.equal(menu.name, 'Claude control'); assert.deepEqual(menu.items, [['Open', 'openPage']]);
  assert.equal(g.log.windows.length, 0, 'opening the sheet alone opens no window');
  g.api[menu.items[0][1]]();
  const { page } = g.log.windows[0];
  assert.deepEqual([page.file, page.width, page.height], [g.api.doGet().file, 1000, 620]);
  assert.equal(g.sheets.size, 0, 'neither one changes the sheet');
});

test('the web page and the two smallest permissions', () => {
  const page = fakeGoogle().api.doGet();
  assert.equal(page.file, 'index'); assert.match(page.tags.viewport, /device-width/);
  const m = JSON.parse(fs.readFileSync(path.join(ROOT, 'appsscript.json'), 'utf8'));
  assert.deepEqual(m.oauthScopes, ['https://www.googleapis.com/auth/spreadsheets.currentonly', 'https://www.googleapis.com/auth/script.container.ui']);
  assert.deepEqual(m.webapp, { access: 'MYSELF', executeAs: 'USER_ACCESSING' });
  const code = fs.readFileSync(path.join(ROOT, 'Code.gs'), 'utf8'), html = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
  assert.equal(code.split('getActiveSpreadsheet()').length, 2, 'the sheet is opened in one place');
  assert.doesNotMatch(code, /openBy|DriveApp|MailApp|GmailApp|UrlFetchApp|getActiveUser|getEffectiveUser|deleteRow|\.clear/);
  assert.doesNotMatch(html, /innerHTML\s*=|insertAdjacentHTML|document\.write|<script src|<link|@import|url\(/);
});
