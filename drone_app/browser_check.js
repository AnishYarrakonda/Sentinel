// Checks the real page in a real browser, with the real program and a pretend drone.
// It needs Node and Playwright, so it isn't part of the normal tests. From the main folder:
//     node drone_app/browser_check.js            every check, and the measured numbers
//     node drone_app/browser_check.js pictures   also saves screenshots in drone_app_pictures/
// The checks run side by side. Each one starts its own program.
'use strict';
const {chromium} = require('playwright');
const {spawn} = require('child_process');
const fs = require('fs'), os = require('os'), path = require('path');

const ROOT = path.dirname(__dirname), PYTHON = (process.env.PYTHON || 'python3').split(' ');
const PICTURES = process.argv.includes('pictures') && path.join(ROOT, 'drone_app_pictures');
const logs = fs.mkdtempSync(path.join(os.tmpdir(), 'drone-app-'));
const wait = ms => new Promise(done => setTimeout(done, ms));
const say = (ok, text) => { console.log((ok ? 'ok    ' : 'WRONG ') + text); if (!ok) process.exitCode = 1; };

// Most checks use the flat view: this computer may draw 3D slowly, and they are about the flight.
async function start(browser, size = {width: 1440, height: 860}, more = {}, real = null, flat = true, slow = false) {
  const app = spawn(PYTHON[0], [...PYTHON.slice(1), '-u', '-m', real ? 'tests.stand_in_radio' : 'drone_app', '--no-browser', '--port', '0', '--out', logs, ...(slow ? ['--like-real'] : [])],
    {cwd: ROOT, detached: true, env: {...process.env, ...real, ...(flat === 'no room' ? {SENTINEL_ROOM: 'none'} : {})}});
  let words = '';
  app.stdout.on('data', d => words += d); app.stderr.on('data', d => words += d);
  while (!/http\S+/.test(words)) { if (app.exitCode !== null) throw Error(words); await wait(50); }
  const context = await browser.newContext({viewport: size, ...more});
  await context.addInitScript(flat => { if (flat === true) localStorage.setItem('sentinel-likes', '{"flat":true}'); else window.keepRoom = true; }, flat);
  const page = await context.newPage();
  page.on('pageerror', e => say(false, 'error on the page: ' + e.message));
  page.on('console', m => { if (m.type() === 'error' && !/WebGL/.test(m.text())) say(false, 'the page says: ' + m.text()); });
  await page.goto(words.match(/http\S+/)[0]);
  await page.waitForSelector('#flights button');
  if (!flat) await page.waitForFunction(() => document.body.hasAttribute('data-room'), null, {timeout: 20000});        // the room comes a moment later
  const own = {app, page, context, words: () => words,
    stage: () => page.evaluate(() => document.body.dataset.stage),
    reach: (stage, timeout = 20000) => page.waitForFunction(s => document.body.dataset.stage === s, stage, {timeout}),
    picture: async name => { if (PICTURES) await page.screenshot({path: path.join(PICTURES, name + '.png')}); },
    async ready(flight = 'hover', problem = '') {
      await page.click(`[data-id=${flight}]`);
      if (problem) await page.selectOption('#problem', problem);
      await page.waitForFunction(() => !document.getElementById('check').disabled);
      await wait(400); await page.click('#check');
    },
    async asking() {        // the page puts the cursor in the box a moment after it asks
      await own.reach('asking'); await page.waitForFunction(() => document.activeElement.id === 'go');
    },
    async fly(flight) {
      await own.ready(flight); await own.asking();
      await page.keyboard.type('go'); await page.keyboard.press('Enter'); await own.reach('flying');
    },
    presses: () => page.evaluate(() => info.presses),
    result: () => page.evaluate(() => info.result),
    end: async () => { await context.close(); try { process.kill(-app.pid, 'SIGKILL'); } catch {} }};
  return own;
}

const CHECKS = {
  async 'start to landing, and how smooth'(browser) {
    const a = await start(browser);
    await a.picture('1-set-up');
    await a.page.click('[data-id=ellipse]'); await wait(500); await a.picture('2-ellipse');
    await a.fly('ellipse');
    await wait(500); say(await a.presses() === 0, 'the ENTER after go is not a press');
    // The gaps between pictures, measured by the page itself over 10 seconds.
    const gaps = await a.page.evaluate(() => new Promise(done => {
      const seen = []; let last = performance.now();
      const next = now => { seen.push(now - last); last = now; seen.length < 600 ? requestAnimationFrame(next) : done(seen.slice(1)); };
      requestAnimationFrame(next); }));
    const fps = 1000 * gaps.length / gaps.reduce((x, y) => x + y, 0), rate = await a.page.evaluate(() => frames.at(-1).rate);
    const gap = await a.page.evaluate(() => frames.at(-1).gap);
    say(fps > 55, `${fps.toFixed(0)} pictures a second, longest gap ${Math.max(...gaps).toFixed(0)} ms`);
    say(rate > 48, `${rate.toFixed(1)} commands a second, longest gap ${gap.toFixed(0)} ms`);
    await a.picture('3-flying');
    await a.reach('over', 40000);
    say((await a.result()).title === 'Flew it all', 'flew an ellipse from start to landing');
    await a.picture('4-how-it-went'); await a.end();
  },
  async 'a held key'(browser) {
    const a = await start(browser); await a.fly('hover'); await wait(2500);
    await a.page.keyboard.down('Enter'); for (let n = 0; n < 15; n++) { await a.page.keyboard.down('Enter'); await wait(40); }
    await a.page.keyboard.up('Enter'); await wait(200);
    say(await a.presses() === 1 && await a.stage() === 'landing', 'a held ENTER counts once');
    say(await a.page.textContent('#land-word') === 'CUT MOTORS, IT DROPS', 'then the button says CUT MOTORS, IT DROPS');
    await a.picture('5-landing'); await a.reach('over'); await a.end();
  },
  async 'go held down'(browser) {
    const a = await start(browser); await a.ready('hover'); await a.asking(); await a.page.keyboard.type('go');
    for (let n = 0; n < 40; n++) { await a.page.keyboard.down('Enter'); await wait(30); }
    await a.page.keyboard.up('Enter');
    say(await a.stage() === 'flying' && await a.presses() === 0, 'holding the ENTER after go does not land it'); await a.end();
  },
  async 'ENTER on a button, then the button'(browser) {
    const a = await start(browser); await a.fly('hover'); await wait(2500);
    await a.page.focus('#land'); await a.page.keyboard.press('Enter'); await wait(150);
    say(await a.presses() === 1, 'ENTER with the LAND button focused counts once');
    await a.page.click('#land'); await wait(150);
    await a.reach('over');
    say((await a.result()).title.startsWith('Motors cut'), 'one key and one button count together and cut the motors'); await a.end();
  },
  async 'ENTER in a settings box'(browser) {
    const a = await start(browser); await a.fly('hover'); await wait(1500);
    await a.page.click('#open-settings'); await wait(200); await a.picture('6-settings');
    const clear = await a.page.evaluate(() => { const b = document.getElementById('land').getBoundingClientRect();
      return [[.02, .1], [.5, .5], [.98, .9]].every(([x, y]) => document.getElementById('land').contains(
        document.elementFromPoint(b.x + x * b.width, b.y + y * b.height))); });
    say(clear, 'nothing covers LAND with the settings open');
    await a.page.click('#keys button'); await a.page.keyboard.press('Enter'); await wait(150);
    say(await a.presses() === 1, 'ENTER lands while the settings wait for a key'); await a.end();
  },
  async 'Ctrl+C on the page, then in Terminal'(browser) {
    const a = await start(browser); await a.fly('hover'); await wait(2500);
    await a.page.keyboard.press('Control+c'); await wait(200);
    say(await a.presses() === 1, 'Ctrl+C on the page lands');
    a.app.stdin.write('\n'); await a.reach('over');
    say((await a.result()).title.startsWith('Motors cut'), 'then ENTER in Terminal cuts'); await a.end();
  },
  async 'closing the page'(browser) {
    const a = await start(browser); await a.fly('hover'); await wait(2500); const at = Date.now();
    await a.page.close(); while (!a.words().includes('LANDING:')) await wait(5);
    say(/LANDING: the page was closed/.test(a.words()), `closing the page lands it after ${Date.now() - at} ms`); await a.end();
  },
  async 'freezing the page'(browser) {
    const a = await start(browser); await a.fly('hover'); await wait(2000); const at = Date.now();
    a.page.evaluate(() => { const end = Date.now() + 4000; while (Date.now() < end); }).catch(() => {});
    while (!a.words().includes('LANDING:')) await wait(5);
    say(/LANDING: the page was closed/.test(a.words()), `a frozen page lands it after ${Date.now() - at} ms`); await a.end();
  },
  async 'hiding the page behind another tab'(browser, headed) {
    if (!headed) return say(true, 'SKIPPED: hiding the page needs a browser with a window (set HEADED=1)');
    const a = await start(browser); await a.fly('hover'); await wait(2000); const at = Date.now();
    const other = await a.context.newPage(); await other.bringToFront();
    while (!a.words().includes('LANDING:') && Date.now() - at < 5000) await wait(5);
    say(/LANDING: the page was closed/.test(a.words()), `a hidden tab lands it after ${Date.now() - at} ms`); await a.end();
  },
  async 'a busy screen'(browser) {
    const taken = [];
    const a = await start(browser);
    for (let n = 0; n < 2; n++) {
      await a.fly('hover');
      // Keep the page 70% busy, the worst case before it visibly stutters.
      await a.page.evaluate(() => { window.busy = setInterval(() => { const end = performance.now() + 35; while (performance.now() < end); }, 50); });
      await wait(1800);
      await a.page.keyboard.press('Enter'); await wait(300); await a.page.click('#land');
      await a.reach('over'); taken.push(parseFloat((await a.result()).numbers.find(x => x[0] === 'Your press took')[1]));
      await a.page.evaluate(() => clearInterval(window.busy)); await a.page.click('#new');
    }
    say(Math.max(...taken) < 100, `with the page kept 70% busy, a press reached the flight in at most ${Math.max(...taken)} ms`); await a.end();
  },
  async 'moving the target'(browser) {        // with the real limits: a quick circle is over before this ends
    const a = await start(browser, undefined, undefined, null, true, true); await a.fly('circle'); await wait(5500);
    const shift = () => a.page.evaluate(() => frames.at(-1).shift.map(v => +v.toFixed(3)));
    await a.page.keyboard.down('ArrowLeft'); await wait(1300); await a.picture('8-moving-the-target');
    await a.page.keyboard.up('ArrowLeft'); await wait(700);
    const moved = await shift(); await wait(300);
    say(moved[1] > 0.15 && (await shift())[1] === moved[1], `the left arrow moves the path ${moved[1]} m left, and it stops when let go`);
    await a.page.keyboard.down('ArrowUp'); await wait(600); await a.page.evaluate(() => dispatchEvent(new Event('blur'))); await wait(700);
    const still = await shift(); await wait(300);
    say(still[0] > 0.05 && (await shift())[0] === still[0], 'a key held while another window opens lets go');
    await a.page.keyboard.up('ArrowUp');
    const to = await a.page.evaluate(() => { const f = frames.at(-1), b = document.getElementById('view').getBoundingClientRect(), o = top_.back(0, 0);
      return [b.x + (o[1] - f.g[1]) * top_.k, b.y + (o[0] - f.g[0]) * top_.k]; });
    await a.page.mouse.move(...to); await a.page.mouse.down(); await a.page.mouse.move(to[0] + 100, to[1], {steps: 8}); await wait(1500);
    const dragged = await shift(); await a.page.mouse.up();
    say(dragged[1] < moved[1] - 0.1, `dragging the target moves it back to ${dragged[1]} m`);
    await a.page.focus('#live-height'); for (let n = 0; n < 10; n++) await a.page.keyboard.press('ArrowLeft');
    await wait(1500); say(Math.abs((await shift())[2] + 0.1) < 0.02, 'the height slider moves it 0.10 m down');
    await a.page.focus('#live-speed'); await a.page.keyboard.press('End'); await wait(900);
    await a.page.keyboard.press('Enter'); await wait(150);
    say(await a.presses() === 1, 'ENTER on a slider lands'); await a.reach('over');
    say(!/PROBLEM/.test(a.words()), 'and it never got too far from its spot'); await a.end();
  },
  async 'a failed check'(browser) {
    const a = await start(browser, {width: 1280, height: 720}, {colorScheme: 'dark'});
    await a.ready('trip', 'station'); await a.reach('blocked');
    say(/base station 2 is heard only/i.test(await a.page.textContent('#checks-bad')), 'a blocked base station stops takeoff and says so');
    await a.picture('7-failed-check-dark');
    await a.page.click('#again'); await a.reach('blocked'); await a.end();
  },
  async 'real mode, with a stand-in for the radio'(browser) {
    const a = await start(browser, undefined, undefined, {SWITCH: 'on'});
    say(await a.page.textContent('#which') === 'REAL DRONE', 'the page says REAL DRONE');
    say(await a.page.isDisabled('#check') && await a.page.locator('#flights button').count() === 3, 'no checks before it connects, and only hover, trip and Free flight');
    await a.page.click('[data-id="Drone 2"]'); await a.picture('9-real-not-connected');
    await a.page.click('#connect'); await a.page.waitForSelector('#drone-now:not([hidden]) #signals b'); await wait(5500);
    await a.picture('10-real-connected');
    say(await a.page.textContent('#station-2-text') === '100%' && /4\.1\d/.test(await a.page.textContent('#battery')), 'signal and battery are live on the ground');
    await a.page.click('[data-id="Drone 1"]'); await wait(300);
    say(await a.page.isDisabled('#check'), 'the other drone has to be connected first');
    await a.page.click('[data-id="Drone 2"]'); await a.fly('hover'); await wait(2500); await a.picture('11-real-flying');
    say(await a.page.isHidden('#steer'), 'no steering'); await a.page.click('#land'); await wait(150);
    say(await a.presses() === 1, 'LAND counts once'); await a.reach('over'); await a.picture('12-real-over');
    say(!/pretend/i.test(await a.page.innerText('body')), 'the word pretend is nowhere on the page');
    await a.page.click('#new'); await wait(300);
    say(await a.page.isDisabled('#check') && /off and on/.test(await a.page.textContent('#link-text')), 'after a flight it asks to turn the drone off and on');
    say(await a.page.textContent('#battery') === '–', 'and shows no old numbers'); await a.end();
  },
  async 'free flight: go, drag up, move, drag down'(browser) {
    const a = await start(browser, undefined, undefined, {SWITCH: 'on'}), m = a.page.mouse;
    // Where to grab in the side view, and the spot this many metres higher.
    const hand = up => a.page.evaluate(up => { const b = document.getElementById('view').getBoundingClientRect(); return [b.left + side.grab[0], b.top + side.grab[1] - up * side.kz]; }, up);
    const pull = async up => { const from = await hand(0), to = await hand(up); await m.move(...from); await m.down(); await m.move(...to, {steps: 10}); };
    await a.page.click('[data-id="Drone 2"]'); await a.page.click('#connect'); await a.page.waitForSelector('#drone-now:not([hidden]) #signals b'); await wait(4000);
    await a.ready('free'); await a.asking(); await pull(0.3); await m.up();
    say(await a.stage() === 'asking', 'dragging without go does nothing');
    await a.page.focus('#go'); await a.page.keyboard.type('go');
    for (let n = 0; n < 15; n++) { await a.page.keyboard.down('Enter'); await wait(30); } await a.page.keyboard.up('Enter');
    await a.reach('armed'); await wait(1500); await a.picture('15-free-drag-up');
    say(await a.stage() === 'armed', 'after go it waits for the drag, also when ENTER was held');
    await pull(0.05); await wait(300); say(await a.stage() === 'armed', 'a small pull is not enough'); await m.up();
    await pull(0.2); await a.reach('flying', 3000); await m.up(); say(true, 'pulled past the line it takes off');
    await wait(3500); const z = () => a.page.evaluate(() => frames.at(-1).p[2]);
    say(Math.abs(await z() - 0.4) < 0.04, 'it climbs to 0.4 m first, whatever the drag was');
    await pull(0.15); await wait(1800); await a.picture('16-free-flying'); await m.up();
    const high = await z(); say(Math.abs(high - 0.55) < 0.04, `pulled up, it goes to ${high.toFixed(2)} m`);
    const to = await a.page.evaluate(() => { const g = frames.at(-1).g, b = document.getElementById('view').getBoundingClientRect(), o = top_.back(0, 0); return {g, q: [b.x + (o[1] - g[1]) * top_.k, b.y + (o[0] - g[0]) * top_.k]}; });
    await m.move(...to.q); await m.down(); await m.move(to.q[0], to.q[1] - 40, {steps: 5}); await wait(1000); await m.up(); await wait(600);
    const g = await a.page.evaluate(() => frames.at(-1).g);
    say(Math.hypot(g[0] - to.g[0], g[1] - to.g[1]) > 0.05 && Math.abs(g[2] - to.g[2]) < 0.02, 'dragged in the view from above it moves sideways and keeps its height');
    await pull(-0.53); await wait(200); await a.picture('17-free-drag-down'); await m.up();
    await a.reach('over'); say((await a.result()).title === 'You landed it' && await a.presses() === 0, 'dragged down to the floor it lands');
    await a.picture('18-free-over'); await a.end();
  },
  async 'the 3D room: drag up, hold on, drag down'(browser) {
    const a = await start(browser, {width: 1000, height: 640}, undefined, {SWITCH: 'on'}, false), m = a.page.mouse;
    await a.page.click('[data-id="Drone 2"]'); await a.page.click('#connect'); await a.page.waitForSelector('#drone-now:not([hidden]) #signals b'); await wait(3000);
    say(await a.page.evaluate(() => !!stage && document.body.hasAttribute('data-room')), 'the room is drawn in 3D');
    const spot = () => a.page.evaluate(() => { const p = spotOf(frames.at(-1)); return stage.spot([p[0], p[1], p[2] + 0.03]); });
    await a.ready('free'); await a.asking(); let [x, y] = await spot(); await m.move(x, y); await m.down(); await m.move(x, y - 90, {steps: 4}); await m.up();
    say(await a.stage() === 'asking', 'dragging in 3D without go does nothing');
    await a.page.focus('#go'); await a.page.keyboard.type('go'); await a.page.keyboard.press('Enter'); await a.reach('armed'); await a.page.evaluate(() => stage.view('room', true)); await wait(300);
    [x, y] = await spot(); await m.move(x, y); await m.down(); await m.move(x, y - 90, {steps: 5}); await a.reach('flying', 4000); say(true, 'pulled up in 3D it takes off');
    await a.page.waitForFunction(() => drag?.kind === 'air'); await m.move(x + 2, y - 91); await wait(1200);
    say(Math.abs(await a.page.evaluate(() => frames.at(-1).g[2]) - 0.4) < 0.03, 'held still after takeoff it stays at 0.4 m');
    await m.move(x + 40, y - 125, {steps: 4}); await wait(3000);
    const p = await a.page.evaluate(() => frames.at(-1).p); say(p[2] > 0.45 && Math.abs(p[1]) > 0.04, `the same hand moves it on, to ${p.map(v => v.toFixed(2))}`); await a.picture('20-room-flying');
    await m.move(x + 30, y + 250, {steps: 8}); await m.up(); await a.reach('over');
    say((await a.result()).title === 'You landed it' && await a.presses() === 0, 'dragged down in 3D it lands'); await a.end();
  },
  async 'the 3D room breaks in the air'(browser) {
    const a = await start(browser, {width: 900, height: 600}, {deviceScaleFactor: 0.4}, null, false); await a.fly('hover'); await wait(1500);
    await a.page.evaluate(() => { stage.draw = () => { throw Error('broken on purpose'); }; }); await wait(1500);
    say(await a.stage() === 'flying' && await a.page.evaluate(() => stage === null && !document.body.hasAttribute('data-room')), 'if the 3D breaks, the flat view takes over and it keeps flying');
    await a.page.keyboard.press('Enter'); await wait(200); say(await a.presses() === 1, 'and ENTER still lands it'); await a.reach('over'); await a.end();
  },
  async 'the 3D room never starts in the air'(browser) {
    const a = await start(browser, {width: 900, height: 600}); await a.fly('hover'); await wait(1000);
    const room = () => a.page.evaluate(() => document.body.hasAttribute('data-room'));
    await a.page.evaluate(() => { window.keepRoom = true; likes.flat = false; keepLikes(); }); await wait(1500);
    say(await a.stage() === 'flying' && !await room(), 'turned on in the air, the 3D room waits'); await a.page.click('#land'); await a.reach('over');
    await a.page.waitForFunction(() => document.body.hasAttribute('data-room'), null, {timeout: 9000}); say(true, 'and it comes once the drone is on the ground'); await a.end();
  },
  async 'a computer that is slow at 3D'(browser) {
    const a = await start(browser, {width: 760, height: 560}, undefined, null, false);
    await a.page.evaluate(() => { window.keepRoom = false; const draw = stage.draw; stage.draw = (...x) => { const end = performance.now() + 500; while (performance.now() < end); draw(...x); }; });
    await a.page.waitForFunction(() => !document.body.hasAttribute('data-room'), null, {timeout: 9000});
    say(/slow at 3D/.test(await a.page.textContent('#sky-note')), 'it changes to the flat view by itself'); await a.fly('hover'); say(true, 'and then it flies'); await a.end();
  },
  async 'a browser without 3D'(browser) {
    const a = await start(browser, {width: 900, height: 600}, undefined, null, false); await a.page.addInitScript(() => { const get = HTMLCanvasElement.prototype.getContext; HTMLCanvasElement.prototype.getContext = function (kind, ...rest) { return kind.startsWith('webgl') ? null : get.call(this, kind, ...rest); }; });
    await a.page.reload(); await a.page.waitForSelector('#flights button'); await wait(800);
    say(/can't draw the room in 3D/.test(await a.page.textContent('#sky-note')), 'without 3D it says so and uses the flat view'); await a.fly('hover'); await wait(500); await a.page.click('#land'); await wait(200);
    say(await a.presses() === 1, 'and LAND works'); await a.end();
  },
  async 'a computer without the room'(browser) {
    const a = await start(browser, {width: 900, height: 600}, undefined, null, 'no room');
    await a.page.waitForFunction(() => document.getElementById('sky-note').textContent);
    say(/isn't on this computer/.test(await a.page.textContent('#sky-note')), 'without the room it says so and uses the flat view'); await a.fly('hover'); say(true, 'and it flies'); await a.end();
  },
  async 'free flight: ENTER and waiting cancel it, on a small screen'(browser) {
    const a = await start(browser, {width: 820, height: 700}, {colorScheme: 'dark'});
    await a.ready('free'); await a.asking(); await a.page.keyboard.type('go'); await a.page.keyboard.press('Enter'); await a.reach('armed');
    await wait(300); await a.picture('19-free-small-dark'); await a.page.keyboard.press('Enter'); await a.reach('blocked'); say(/typed or pressed/.test(await a.page.textContent('body')), 'ENTER while it waits cancels');
    await a.page.click('#again'); await a.asking(); await a.page.keyboard.type('go'); await a.page.keyboard.press('Enter'); await a.reach('armed');
    await a.reach('blocked', 13000); say(/within 10 seconds/.test(await a.page.textContent('body')), 'after 10 seconds the go is gone'); await a.end();
  },
  async 'real mode, a weak station and the switch off'(browser) {
    const a = await start(browser, {width: 1280, height: 720}, {colorScheme: 'dark'}, {STATION_2: '0.2'});
    await a.page.click('[data-id="Drone 2"]'); await a.page.click('#connect'); await a.page.waitForSelector('#signals .bad'); await wait(5000);
    await a.picture('13-real-weak-dark'); await a.ready(); await a.reach('blocked');
    const why = await a.page.textContent('#checks-bad');
    say(/base station 2 is heard only [12]\d%/i.test(why) && /switched off/i.test(why), 'both reasons are on the screen'); await a.picture('14-real-blocked-dark');
    await a.end();
  },
  async 'a wrong word, and a slider at its end'(browser) {
    const a = await start(browser, undefined, undefined, null, true, true); await a.page.click('[data-id=helix]'); await wait(900);
    await a.page.focus('#slider-size'); await a.page.keyboard.press('End'); await wait(900);
    const size = +await a.page.inputValue('#slider-size');
    say(size < 1.2 && !await a.page.isDisabled('#check'), `the helix slider stops at ${size} m, where the checks stop it`);
    await a.page.click('[data-id=hover]'); await wait(300);
    await a.ready('hover'); await a.asking(); await a.page.keyboard.type('yes'); await a.page.keyboard.press('Enter');
    await a.reach('blocked'); say(true, 'a wrong word does not fly'); await a.end();
  }};

(async () => {
  if (PICTURES) fs.mkdirSync(PICTURES, {recursive: true});
  const headed = !!process.env.HEADED, only = process.env.ONLY;
  const room = fs.existsSync(path.join(process.env.SENTINEL_ROOM || path.join(path.dirname(ROOT), 'drone-room'), 'room.js'));
  if (!room) console.log("skip  the 3D checks: the 3D room isn't on this computer");
  const names = Object.keys(CHECKS).filter(n => (!only || n.includes(only)) && (room || !/3D/.test(n)));
  const run = async name => {
    const browser = await chromium.launch({headless: !headed, args: headed ? [] : ['--enable-unsafe-swiftshader']});
    try { await CHECKS[name](browser, headed); } catch (why) { say(false, `${name}: ${why.message.split('\n')[0]}`); }
    await browser.close();
  };
  // The ones that measure run alone. The rest can share the computer.
  const measure = names.filter(n => /smooth|busy/.test(n)), rest = names.filter(n => !measure.includes(n));
  for (let n = 0; n < rest.length; n += 4) await Promise.all(rest.slice(n, n + 4).map(run));
  for (const name of measure) await run(name);
  fs.rmSync(logs, {recursive: true, force: true});
  process.exit();
})();
