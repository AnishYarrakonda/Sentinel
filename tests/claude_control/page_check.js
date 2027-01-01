/* Opens the real page in a real browser (needs Playwright, so GitHub doesn't run it).
   Run: node tests/claude_control/page_check.js [folder for pictures]   (PART=1 or PART=2 runs one part)
   Part 1 joins index.html to the real Code.gs on a pretend sheet. Part 2 uses the DEMO. */
'use strict';
const assert = require('node:assert/strict');
const path = require('path');
const { chromium } = require('playwright');
const { fakeGoogle } = require('./fake_google.js');

const PAGE = 'file://' + path.join(__dirname, '..', '..', 'claude_control', 'index.html');
const only = process.env.PART;
const pictures = process.argv[2];
const errors = [];
const say = text => console.log('ok  ' + text);

async function open(browser, options, before) {
  const page = await (await browser.newContext(options)).newPage();
  page.setDefaultTimeout(6000);
  page.on('pageerror', e => errors.push(String(e)));
  page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
  page.on('request', r => { if (!/^(file|blob|data):/.test(r.url())) errors.push('asked for ' + r.url()); });
  page.on('dialog', d => { errors.push('a pop-up: ' + d.message()); d.dismiss(); });
  if (before) await before(page);
  await page.goto(PAGE);
  return page;
}
/* Puts the real Code.gs behind google.script.run, with a short wait like Google's. */
const join = (g, wait) => async page => {
  await page.exposeFunction('askCode', async (fn, args) => { await new Promise(r => setTimeout(r, wait.ms)); if (wait.fail) { wait.fail--; throw new Error('NetworkError'); } wait.calls.push(fn); return g.api[fn](...args); });
  await page.addInitScript(() => {
    const runner = (yes, no) => new Proxy({}, { get: (_, k) => k === 'withSuccessHandler' ? f => runner(f, no) : k === 'withFailureHandler' ? f => runner(yes, f) : (...a) => { window.askCode(k, a).then(yes, no); } });
    window.google = { script: { run: runner() } };
  });
};
const card = (page, who) => page.getByRole('article', { name: who + "'s Claude" });
const wide = page => page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth);

(async () => {
  const browser = await chromium.launch();
  if (only !== '2') await realCode(browser);
  if (only !== '1') await demo(browser);
  assert.deepEqual(errors, []);
  say('no errors, no pop-ups, and nothing loaded from the internet');
  await browser.close();
})().catch(e => { console.error(e, errors); process.exit(1); });

/* ---- Part 1: the page with the real Code.gs ---- */
async function realCode(browser) {
  const g = fakeGoogle(); g.api.setup();
  const t = m => g.api.pacific_(new Date(Date.now() - m * 60000));
  ['Anish', 'Working', '<img src=x onerror=alert(1)>', 'javascript:alert(1)', t(5)].forEach((v, c) => g.put('Claudes', 3, c + 1, v));
  ['Shreyas', 'Working', 'Old news', 'https://claude.ai/', t(200)].forEach((v, c) => g.put('Claudes', 4, c + 1, v));
  ['TD1', 'TD2', 'TD3'].forEach((td, i) => [i + 1, td, 'Job ' + td, 'Anish', 'Not started'].forEach((v, c) => g.put('Jobs', i + 2, c + 1, v)));
  [['Q1', 'TD1', '<script>alert(1)</script>?', 'Blue', 'Vedhanth'], ['Q2', 'TD2', 'How many?', '', 'Anish']].forEach((q, i) => q.forEach((v, c) => g.put('Questions', i + 2, c + 1, v)));
  const wait = { ms: 150, fail: 0, calls: [] };
  const page = await open(browser, { viewport: { width: 1280, height: 900 } }, join(g, wait));
  await page.getByRole('heading', { name: 'Who are you?' }).waitFor();
  await page.keyboard.press('Escape');
  assert.ok(await page.locator('#who').isVisible());
  await page.fill('#whoname', 'me@example.com'); await page.getByRole('button', { name: 'Use this name' }).click();
  assert.ok(await page.locator('#who').isVisible());
  await page.fill('#whoname', 'Anish Lastname'); await page.getByRole('button', { name: 'Use this name' }).click();
  await page.getByText('You are Anish.').waitFor();
  assert.equal(await page.locator('#demo').isVisible(), false);
  say('the first visit asks who you are, refuses an email, and keeps the first name only');

  assert.match(await card(page, 'Anish').innerText(), /Working[\s\S]*<img src=x/);
  assert.equal(await card(page, 'Anish').getByRole('link').count(), 0);
  assert.equal(await card(page, 'Shreyas').getByRole('link').count(), 1);
  assert.match(await card(page, 'Shreyas').innerText(), /Unknown[\s\S]*No news since/);
  say('sheet text stays text, only https links open, and old news says so');

  wait.ms = 500;
  await card(page, 'Anish').getByRole('button', { name: "Pause Anish's Claude" }).click();
  assert.match(await card(page, 'Anish').innerText(), /Saving the pause/);
  await card(page, 'Anish').getByText('Pause asked, not seen yet.').waitFor();
  assert.doesNotMatch(await card(page, 'Anish').innerText(), /Paused/);
  wait.ms = 50;
  g.put('Orders', 2, 7, "Anish's Claude, " + t(0)); await page.getByRole('button', { name: 'Read again' }).click();
  await card(page, 'Anish').getByText('Pause seen. It has not said it paused yet.').waitFor();
  assert.doesNotMatch(await card(page, 'Anish').innerText(), /Paused/);
  g.put('Claudes', 3, 2, 'Paused'); await page.keyboard.press('Escape'); await page.locator('h1').click(); await page.keyboard.press('r');
  await card(page, 'Anish').getByText('Paused', { exact: true }).waitFor();
  await card(page, 'Anish').getByRole('button', { name: "Resume Anish's Claude" }).waitFor();
  say('a pause goes Saving, not seen yet, seen, and only then Paused');

  await page.fill('#order', 'half a sente'); g.put('Claudes', 2, 3, 'Something new');
  await page.evaluate(() => { window.boxWas = document.getElementById('order'); });
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
  await card(page, 'Vedhanth').getByText('Something new').waitFor();
  assert.ok(await page.evaluate(() => document.activeElement === window.boxWas && window.boxWas.value === 'half a sente'));
  say('the page updates without touching a box someone is typing in');

  wait.fail = 1;
  await page.fill('#order', '=1+1 <b>'); await page.getByRole('button', { name: 'Send order' }).click();
  await page.getByText('Order: not saved.').waitFor(); assert.equal(g.rows('Orders').length, 1);
  await page.getByRole('button', { name: 'Try again' }).click(); await page.getByText('Saved in the sheet').waitFor();
  assert.deepEqual(g.rows('Orders').slice(1).map(r => r[5]), ['=1+1 <b>', '=1+1 <b>', '=1+1 <b>']);
  say('a save that fails says so, and Try again saves it once');

  await page.getByRole('button', { name: 'Use this: Blue' }).click(); await page.getByText('Answered (1)').waitFor();
  g.put('Questions', 3, 6, 'Seven'); g.put('Questions', 3, 7, 'Vedhanth');
  await page.fill('#q-Q2', 'Nine'); await page.getByRole('button', { name: 'Save answer' }).click();
  await page.getByText('Vedhanth answered this first: "Seven"').waitFor();
  await page.getByRole('button', { name: 'Put it back in the box' }).click();
  assert.equal(g.rows('Questions')[1][5], 'Seven'); assert.equal(g.rows('Questions')[0][5], 'Blue');
  say('one tap uses the suggested answer, and nobody overwrites a newer answer');

  const jobs = () => page.locator('#joblist li').evaluateAll(l => l.map(x => x.dataset.td).join(' '));
  await page.getByRole('button', { name: 'Move TD3 up' }).focus(); await page.keyboard.press('Enter');
  assert.equal(await jobs(), 'TD1 TD3 TD2');
  assert.equal(await page.evaluate(() => document.activeElement.dataset.k), 'up-TD3');
  await page.keyboard.press('Enter'); await page.waitForTimeout(400);
  assert.equal(await jobs(), 'TD3 TD1 TD2'); assert.deepEqual(g.rows('Jobs').map(r => r[0]), ['2', '3', '1']);
  const grip = await page.locator('[data-k="grip-TD3"]').boundingBox(), lastRow = await page.locator('#joblist li').last().boundingBox();
  await page.mouse.move(grip.x + 10, grip.y + 10); await page.mouse.down(); await page.mouse.move(grip.x + 10, lastRow.y + lastRow.height - 4, { steps: 8 }); await page.mouse.up();
  await page.waitForTimeout(300); assert.equal(await jobs(), 'TD1 TD2 TD3'); assert.deepEqual(g.rows('Jobs').map(r => r[0]), ['1', '2', '3']);
  await page.selectOption('#job-TD2', 'Shreyas'); await page.getByText('Saved in the sheet').waitFor(); assert.equal(g.rows('Jobs')[1][3], 'Shreyas');
  say('jobs move with the keyboard and by dragging, and can change hands');

  await page.getByRole('button', { name: "Type new usage numbers for Shreyas's Claude" }).click();
  await page.fill('#use-Shreyasa', '140'); await page.getByRole('button', { name: 'Save usage' }).click(); assert.equal(g.rows('Claudes')[2][5], '');
  await page.fill('#use-Shreyasa', '14'); await page.getByRole('button', { name: 'Save usage' }).click(); await page.getByText('14%').waitFor(); await page.waitForTimeout(400);
  assert.deepEqual(g.rows('Claudes')[2].slice(5, 7), ['14%', 'Unknown']);
  g.put('Claudes', 4, 8, t(301)); await page.getByRole('button', { name: 'Read again' }).click(); await page.getByText('more than 5 hours old').waitFor();
  say('usage is checked, and the 5-hour number is unknown after 5 hours');

  await page.evaluate(() => { Object.defineProperty(document, 'hidden', { value: true, configurable: true }); document.dispatchEvent(new Event('visibilitychange')); });
  await page.keyboard.press('Escape'); await page.locator('h1').click(); await page.keyboard.press('s');
  await page.getByRole('radio', { name: 'Very large' }).check(); await page.getByRole('radio', { name: 'Dark' }).check(); await page.waitForTimeout(700);
  assert.equal(JSON.parse(g.log.props.get('settings')).theme, 'dark');
  await page.reload(); await page.getByText('You are Anish.').waitFor(); assert.equal(await page.evaluate(() => document.documentElement.dataset.size), 'huge');
  say('settings are still there after loading the page again');

  const clock = await open(browser, { viewport: { width: 1280, height: 900 } }, async p => { await p.clock.install(); await join(g, wait)(p); });
  await clock.getByText('You are Anish.').waitFor(); wait.calls.length = 0;
  await clock.clock.runFor(61000); await clock.waitForTimeout(200); assert.equal(wait.calls.length, 1);
  await clock.evaluate(() => { Object.defineProperty(document, 'hidden', { value: true, configurable: true }); document.dispatchEvent(new Event('visibilitychange')); });
  await clock.clock.runFor(600000); await clock.waitForTimeout(200); assert.equal(wait.calls.length, 1);
  say('it reads the sheet every minute, and not at all while the page is hidden');

  const window2 = await open(browser, { viewport: { width: 1000, height: 620 } }, join(g, wait));
  await window2.getByText('You are Anish.').waitFor(); await card(window2, 'Vedhanth').getByRole('button', { name: "Pause Vedhanth's Claude" }).click();
  await window2.waitForTimeout(400); assert.ok(g.rows('Orders').some(r => r[3] === 'Vedhanth' && r[4] === 'PAUSE'));
  say('a pause works at the size of the sheet\'s window');

  const locked = await open(browser, {}, join(fakeGoogle({ noSheet: 'throws' }), wait));
  await locked.getByText('The page can\u2019t reach its sheet').waitFor(); assert.equal(await locked.getByText('DEMO').count(), 0);
  say('if the small permission does not work, the page says stop');

}

/* ---- Part 2: the DEMO, on a phone, a laptop and in the sheet's window, light and dark ---- */
async function demo(browser) {
  for (const colorScheme of ['light', 'dark']) {
    const { log } = (g => { g.api.openPage(); return g; })(fakeGoogle()), { width, height } = log.windows[0].page;
    const p = await open(browser, { viewport: { width, height }, colorScheme, reducedMotion: 'reduce', deviceScaleFactor: pictures ? 2 : 1 });
    await p.getByRole('button', { name: 'Vedhanth', exact: true }).click(); await p.getByText('You are Vedhanth.').waitFor(); await p.waitForTimeout(300);
    if (pictures) await p.screenshot({ path: path.join(pictures, 'window-' + colorScheme + '.png') });
    for (const size of ['Normal', 'Very large']) {
      await p.getByRole('button', { name: 'Settings' }).click(); await p.getByRole('radio', { name: size }).check(); await p.waitForTimeout(50);
      const b = await p.locator('#settings').boundingBox(); assert.ok(b.y >= 0 && b.y + b.height <= height, 'the settings fit in the window');
      await p.getByRole('button', { name: 'Close' }).click(); assert.ok(await wide(p), 'sideways scroll in the window');
    }
    assert.ok(await card(p, 'Vedhanth').getByText('To stop it at once').isVisible());
    await p.getByRole('heading', { name: 'What this page can\'t do' }).scrollIntoViewIfNeeded(); assert.ok(await p.getByText('It never controls a drone').isVisible());
    say('DEMO in the sheet\'s window, ' + width + ' by ' + height + ' px, ' + colorScheme);
  }
  for (const width of [375, 1280]) for (const colorScheme of ['light', 'dark']) {
    const p = await open(browser, { viewport: { width, height: width === 375 ? 812 : 860 }, colorScheme, reducedMotion: 'reduce', hasTouch: width === 375, deviceScaleFactor: pictures ? 2 : 1 });
    await p.getByRole('button', { name: 'Vedhanth', exact: true }).click(); await p.getByText('You are Vedhanth.').waitFor(); await p.waitForTimeout(300);
    assert.ok(await p.locator('#demo').getByText('DEMO.').isVisible());
    if (pictures) await p.screenshot({ path: path.join(pictures, width + '-' + colorScheme + '.png'), fullPage: true });
    assert.ok(await wide(p), 'sideways scroll at ' + width);
    const small = await p.evaluate(() => [...document.querySelectorAll('button,a,select,input:not([type=radio]):not([type=checkbox]),textarea')].filter(e => e.offsetParent && (e.offsetHeight < 43.5 || e.offsetWidth < 43.5)).map(e => e.outerHTML.slice(0, 90)));
    assert.deepEqual(small, []);
    if (width === 375) {
      const grip = p.locator('[data-k="grip-TD901"]'); await grip.scrollIntoViewIfNeeded();
      const b = await grip.boundingBox(), end = await p.locator('#joblist li').nth(1).boundingBox(), finger = await p.context().newCDPSession(p), x = b.x + 20;
      await finger.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y: b.y + 20 }] });
      for (let i = 1; i <= 8; i++) await finger.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x, y: b.y + 20 + (end.y + end.height - b.y - 30) * i / 8 }] });
      await finger.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
      assert.equal(await p.locator('#joblist li').first().getAttribute('data-td'), 'TD902', 'dragging with a finger');
    }
    await p.getByRole('button', { name: 'Settings' }).click(); await p.getByRole('radio', { name: 'Very large' }).check(); await p.waitForTimeout(100); assert.ok(await wide(p), 'sideways scroll with very large text at ' + width);
    if (pictures) await p.screenshot({ path: path.join(pictures, 'settings-' + width + '-' + colorScheme + '.png') });
    await p.getByRole('button', { name: 'Close' }).click();
    await p.getByRole('button', { name: 'Pretend the Claudes read the sheet' }).click(); await card(p, 'Anish').getByText('Pause seen').waitFor();
    await p.getByRole('button', { name: 'Pretend the Claudes read the sheet' }).click(); await card(p, 'Anish').getByText('Paused', { exact: true }).waitFor();
    say('DEMO at ' + width + ' px, ' + colorScheme);
  }
}
