'use strict';
/* The screen. It shows what the program says and sends back what the person does.
   It never decides anything about safety: the flight program does that.

   window.makeLink() in link.js gives the connection to the program. */

const $ = id => document.getElementById(id);
const all = (where, root = document) => [...root.querySelectorAll(where)];
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const AIR = new Set(['flying', 'landing']);
const STEP_OF = {ready: 'ready', listening: 'checks', asking: 'checks', armed: 'checks', blocked: 'checks',
                 flying: 'fly', landing: 'fly', over: 'over'};

// ---------- what this person likes, kept in this browser ----------

const DEFAULTS = {
  theme: 'auto', flat: false, feelKeys: 1, feelDrag: 1,
  shows: {off: true, height: true, battery: true, signal: true, words: true, trail: true,
          side: true, 'speed-check': false},
  keys: {away: 'ArrowUp', fans: 'ArrowDown', cooler: 'ArrowLeft', desk: 'ArrowRight',
         up: 'w', down: 's'}};
const SHOWS = {off: 'Off its spot', height: 'Height', battery: 'Battery', signal: 'Base stations',
               words: 'What happened', trail: 'Trail behind the drone', side: 'View from the side',
               'speed-check': 'How smooth it runs'};
const MOVES = {away: ['Forward', [1, 0, 0]], fans: ['Back', [-1, 0, 0]],
               cooler: ['Left', [0, 1, 0]], desk: ['Right', [0, -1, 0]],
               up: ['Higher', [0, 0, 1]], down: ['Lower', [0, 0, -1]]};
function remember(name, value) { try { localStorage.setItem(name, JSON.stringify(value)); } catch {} }
function recall(name) { try { return JSON.parse(localStorage.getItem(name)); } catch { return null; } }
function likesFrom(old) {
  old = old || {};
  if (old.theme === 'light') old = {...old, theme: 'day'}; if (old.theme === 'dark') old = {...old, theme: 'night'};
  return {...DEFAULTS, ...old, shows: {...DEFAULTS.shows, ...old.shows},
          keys: {...DEFAULTS.keys, ...old.keys}};
}
let likes = likesFrom(recall('sentinel-likes'));
let saved = recall('sentinel-setups') || {};

// ---------- the newest things the program said ----------

let info = null;               // changes now and then: stage, checks, words, result
let plan = null;               // the answer to the last preview: path, allowed ranges
let frames = [];               // the last few moments, to draw smoothly between them
let trail = [];
let setup = null;
let answering = false, askAgain = false;
let goSent = false;            // go is on its way, so a press already has to reach the program
const inAir = () => !!info && AIR.has(info.stage);
const armed = () => !!info && info.stage === 'armed';      // go was typed, nothing spins yet
const canStop = () => inAir() || goSent || armed();

const link = window.makeLink();

function send(what, data) {
  return Promise.resolve(link.send(what, data)).catch(() => undefined);
}

// ---------- stopping. Read this part first ----------

/* One press = one call to press(). The program counts them, not this page:
   the first lands, the second cuts. */
function press(from) {
  send('press', {from, at: performance.timeOrigin + performance.now()});
  if (inAir()) $('land').animate?.([{transform: 'scale(.985)'}, {transform: 'none'}], 120);
}

addEventListener('keydown', event => {
  const enter = event.key === 'Enter', ctrlC = event.ctrlKey && event.key.toLowerCase() === 'c';
  if (!enter && !ctrlC) return;
  if (canStop()) {
    // Before anything else on the page sees it, so a button with the focus can't add a second press.
    event.preventDefault(); event.stopImmediatePropagation();
    if (!event.repeat) press(enter ? 'ENTER' : 'Ctrl+C');
  } else if (enter && event.repeat) {
    event.preventDefault(); event.stopImmediatePropagation();      // a held key never answers a question
  }
}, true);
addEventListener('keyup', event => {
  if (event.key === 'Enter' && canStop()) { event.preventDefault(); event.stopImmediatePropagation(); }
}, true);

const land = $('land');
land.addEventListener('pointerdown', event => {
  if (event.button !== 0 || !info) return;
  event.preventDefault();
  if (canStop()) press('button');
});
land.addEventListener('click', event => {       // only the space bar or a screen reader: detail is 0
  if (event.detail === 0 && canStop()) press('button');
});

// ---------- before takeoff ----------

$('go-form').addEventListener('submit', event => {
  event.preventDefault();
  const text = $('go').value;
  $('go').value = '';
  goSent = true;
  send('line', {text});
});
all('[data-do]').forEach(b => b.addEventListener('click', () => send(b.dataset.do)));
$('check').addEventListener('click', () => send('check', {setup, problem: $('problem').value}));
$('again').addEventListener('click', () => send('check', {setup, problem: $('problem').value}));
$('new').addEventListener('click', () => send('back'));

const ICONS = {hover: '<path d="M22 24V9m-5 5 5-5 5 5M12 25h20"/>',
  trip: '<path d="M6 20V10h32v10M2 24l8 0M34 24h8"/>', line: '<path d="M6 14h32m-5-5 5 5-5 5M11 9l-5 5 5 5"/>',
  circle: '<circle cx="22" cy="14" r="10"/>', ellipse: '<ellipse cx="22" cy="14" rx="17" ry="9"/>',
  free: '<path d="M22 21V4m-4 4 4-4 4 4M36 14H8m4-4-4 4 4 4M32 10l4 4-4 4M10 25h24"/>',
  helix: '<path d="M10 23c0-5 24-3 24-7S10 15 10 11s24-3 24-7"/>'};

// ---------- a real drone ----------

/* Pretend or real comes from the program, never from a word in the page. */
function which() {
  document.body.toggleAttribute('data-real', info.real);
  $('which').textContent = info.real ? 'REAL DRONE' : 'PRETEND DRONES';
  $('pretend-note').textContent = info.real ? 'Practice only. One drone, fan wall unpowered, supervisor here, safety glasses on.'
    : 'Nothing real can move. Real flights are off.';
  $('which-flight').textContent = info.real ? "Practice flight. It doesn't count as data."
    : 'Pretend flight. These numbers test the program. They are not a result.';
}
const linked = () => !info.real || info.link.state === 'on' && info.link.name === setup.drone;
let fits = false;
function canCheck() { $('check').disabled = !fits || !linked(); }
function linkNews() {
  if (!info.real) return;
  const {state, name, text} = info.link, mine = name === setup.drone, on = state === 'on' || state === 'quiet';
  $('connect-box').hidden = false;
  $('connect').hidden = on && mine; $('connect').disabled = state === 'connecting';
  $('connect').textContent = state === 'connecting' ? 'Connecting' : `Connect ${setup.drone}`;
  $('disconnect').hidden = !on;
  $('link-text').textContent = text || "Connecting doesn't spin anything. Do it when everyone is clear.";
  $('drone-now').hidden = state !== 'on';
  if (state !== 'on' && info.stage !== 'over' && frames.length) {
    frames = []; offset = null;           // old numbers would look like live ones
    for (const id of ['height', 'battery', 'station-1-text', 'station-2-text']) $(id).textContent = '–';
    for (const id of ['battery-bar', 'station-1', 'station-2']) bar(id, 0);
  }
  canCheck();
}
let rowsAt = 0;
function droneNow(rows, now) {
  if (!rows || now - rowsAt < 200) return;
  rowsAt = now;
  const big = rows.slice(0, 2), word = r => r.ok ? 'OK' : r.needs;
  $('signals').replaceChildren(...big.map(r => {
    const d = document.createElement('div'), name = document.createElement('span'), b = document.createElement('b'), s = document.createElement('span');
    d.className = r.ok ? 'good' : 'bad'; name.textContent = r.name; b.textContent = r.value; s.textContent = word(r);
    d.append(name, b, s); return d; }));
  $('drone-rows').replaceChildren(...rows.slice(2).flatMap(r => {
    const dt = document.createElement('dt'), dd = document.createElement('dd');
    dt.textContent = r.name; dd.textContent = r.ok ? r.value : `${r.value}, ${r.needs}`; dd.className = r.ok ? 'good' : 'bad';
    return [dt, dd]; }));
}
$('connect').addEventListener('click', () => { $('connect').disabled = true; send('connect', {drone: setup.drone}); });
$('disconnect').addEventListener('click', () => send('disconnect'));

function buildSetup() {
  setup = setup || {...info.options.first};
  $('drones').innerHTML = ''; $('flights').innerHTML = '';
  for (const d of info.options.drones) {
    const b = document.createElement('button');
    b.type = 'button'; b.textContent = d.name; b.disabled = !d.ok; b.dataset.id = d.name;
    b.onclick = () => { setup.drone = d.name; changed(); };
    $('drones').append(b);
  }
  for (const f of info.options.flights) {
    const b = document.createElement('button');
    b.type = 'button'; b.dataset.id = f.id;
    b.innerHTML = `<svg viewBox="0 0 44 28" aria-hidden="true">${ICONS[f.id] || ''}</svg>`;
    b.append(f.name);
    b.onclick = () => { setup.flight = f.id; buildSliders(); changed(); };
    $('flights').append(b);
  }
  $('problem-row').hidden = !(info.options.problems || []).length;
  $('problem').innerHTML = '';
  for (const p of info.options.problems || []) $('problem').add(new Option(p.name, p.id));
  $('save-row').hidden = $('both-hint').hidden = info.real;
  buildSliders(); listSaved(); changed();
}
const flightNow = () => info.options.flights.find(f => f.id === setup.flight);

function slider(s, value, onInput, where = 'slider-') {
  const row = document.createElement('div');
  row.className = 'slider';
  const id = where + s.id;
  const label = document.createElement('label'); label.htmlFor = id; label.textContent = s.name;
  const out = document.createElement('output'); out.htmlFor = id;
  const input = Object.assign(document.createElement('input'),
    {type: 'range', id, min: s.min, max: s.max, step: s.step});
  input.value = value;
  const shown = v => `${Number(v).toFixed(s.digits ?? 2)} ${s.unit}`.trim();
  const paint = () => { out.value = shown(input.value); input.setAttribute('aria-valuetext', out.value); };
  input.range = (lo, hi) => {             // the part of the slider the checks allow
    const share = v => 100 * (v - s.min) / (s.max - s.min);
    input.allowed = [lo, hi];
    input.style.setProperty('--from', share(lo) + '%'); input.style.setProperty('--to', share(hi) + '%');
  };
  input.addEventListener('input', () => {
    const [lo, hi] = input.allowed || [s.min, s.max];
    if (+input.value < lo - 1e-9 || +input.value > hi + 1e-9) input.value = clamp(+input.value, lo, hi);
    paint(); onInput(+input.value);
  });
  input.show = v => { input.value = v; paint(); };
  input.range(s.min, s.max); paint();
  row.append(label, out, input);
  return {row, input};
}
let sliders = {};
function buildSliders() {
  const f = flightNow();
  $('slider-list').innerHTML = ''; sliders = {};
  $('sliders').querySelector('legend').textContent = f.sliders.length ? 'Shape and speed' : 'Height and speed';
  for (const s of f.sliders) {
    const key = f.id + '.' + s.id;
    if (setup[key] === undefined) setup[key] = s.value;
    const made = slider(s, setup[key], v => { setup[key] = v; changed(); });
    sliders[s.id] = made.input; $('slider-list').append(made.row);
  }
  $('fixed-hint').textContent = f.note || '';
}
/* Ask the program what this setup looks like and if it fits. One question at a time, so a
   fast slider can't pile them up. */
async function changed() {
  for (const b of $('drones').children) b.setAttribute('aria-pressed', b.dataset.id === setup.drone);
  for (const b of $('flights').children) b.setAttribute('aria-pressed', b.dataset.id === setup.flight);
  linkNews();
  if (answering) { askAgain = true; return; }
  answering = true;
  do {
    askAgain = false;
    const answer = await send('preview', {setup});
    if (!answer || !answer.path && !answer.why) continue;
    if (answer.path) plan = answer;
    const why = answer.why || [];
    $('fit').textContent = why.length ? "Doesn't fit: " + why.join('. ') : '';
    fits = !!answer.ok; canCheck();
    if (askAgain) continue;
    // The slow half: how far each slider may go. Only once the slider rests.
    const full = await send('preview', {setup, ranges: true});
    if (!askAgain && full?.ranges)
      for (const [id, [lo, hi]] of Object.entries(full.ranges)) sliders[id]?.range(lo, hi);
  } while (askAgain);
  answering = false;
}

function listSaved() {
  const names = Object.keys(saved).sort();
  $('saved').hidden = !names.length || info.real;
  $('saved-list').innerHTML = '';
  $('saved-list').add(new Option('Pick one', ''));
  for (const name of names) $('saved-list').add(new Option(name, name));
}
$('saved-list').addEventListener('change', () => {
  const one = saved[$('saved-list').value];
  if (one) { setup = {...info.options.first, ...one}; buildSliders(); changed(); }
});
$('saved-delete').addEventListener('click', () => {
  delete saved[$('saved-list').value]; remember('sentinel-setups', saved); listSaved();
});
function saveSetup() {
  const name = $('save-name').value.trim();
  if (!name) { $('save-name').focus(); return; }
  saved[name] = {...setup}; remember('sentinel-setups', saved); listSaved();
  $('saved-list').value = name; $('save-name').value = '';
}
$('save').addEventListener('click', saveSetup);
$('save-name').addEventListener('keydown', e => { if (e.key === 'Enter') saveSetup(); });

// ---------- moving the target while it flies ----------

const held = new Set();
let drag = null, steerNumber = Date.now();
/* Numbered, because two requests can overtake each other. The program drops an old one. */
const steer = data => send('steer', {...data, number: ++steerNumber});
function push() {
  const way = [0, 0, 0];
  for (const m of held) MOVES[m][1].forEach((v, i) => way[i] += v);
  steer({push: way.map(v => clamp(v, -1, 1) * likes.feelKeys)});
  all('#pad button').forEach(b => b.classList.toggle('held', held.has(b.dataset.move)));
}
function hold(move, on) {
  if (on === held.has(move)) return;
  on ? held.add(move) : held.delete(move);
  push();
}
setInterval(() => { if (held.size) push(); }, 150);      // the program forgets a key it stops hearing about
function letGo() {
  if (held.size) { held.clear(); push(); }
  if (drag) { const was = drag; drag = null; if (was.kind === 'top') steer({drag: null}); if (was.kind === 'side') steer({height: null});
    if (was.kind === 'level') steer({drag: null}); if (was.kind === 'air') steer({drag: null, height: null});
    $('view').classList.remove('grabbing'); $('stage').classList.remove('grabbing'); stage?.turning(true); }
}
const keyName = e => e.key.length === 1 ? e.key.toLowerCase() : e.key;
const typing = e => e.target.matches?.('input,select,textarea');
addEventListener('keydown', event => {
  if (!inAir() || !info.can_steer || typing(event) || event.ctrlKey || event.metaKey || event.altKey) return;
  const move = Object.keys(MOVES).find(m => likes.keys[m] === keyName(event));
  if (move && (info.can_rise || !MOVES[move][1][2])) { event.preventDefault(); hold(move, true); }
});
addEventListener('keyup', event => {
  const move = Object.keys(MOVES).find(m => likes.keys[m] === keyName(event));
  if (move) hold(move, false);
});
addEventListener('blur', letGo);
document.addEventListener('visibilitychange', () => { if (document.hidden) letGo(); });

const NAMES = {ArrowUp: '↑', ArrowDown: '↓', ArrowLeft: '←', ArrowRight: '→', ' ': 'Space'};
const keyText = k => NAMES[k] || (k.length === 1 ? k.toUpperCase() : k);
function buildPad() {
  $('pad').innerHTML = '';
  for (const m of [null, 'away', null, 'up', 'cooler', 'fans', 'desk', 'down']) {
    if (!m) { $('pad').append(document.createElement('span')); continue; }
    const b = document.createElement('button');
    b.type = 'button'; b.dataset.move = m;
    b.innerHTML = `<kbd>${keyText(likes.keys[m])}</kbd>`; b.append(MOVES[m][0]);
    b.addEventListener('pointerdown', e => { b.setPointerCapture(e.pointerId); hold(m, true); });
    for (const end of ['pointerup', 'pointercancel', 'lostpointercapture']) b.addEventListener(end, () => hold(m, false));
    $('pad').append(b);
  }
}
let liveSliders = {};
function buildLive() {
  $('live-sliders').innerHTML = ''; liveSliders = {};
  for (const s of info.live || []) {
    const made = slider(s, s.value, v => steer({[s.id]: v}), 'live-');
    made.input.addEventListener('pointerup', () => made.input.blur());     // so the arrow keys steer again
    liveSliders[s.id] = made.input; $('live-sliders').append(made.row);
  }
}

// ---------- what the program says ----------

function onInfo(news) {
  const before = info;
  info = news;
  if (info.plan && info.stage !== 'ready') plan = info.plan;      // exactly what is being flown
  document.body.dataset.stage = info.stage;
  document.body.toggleAttribute('data-air', inAir());
  document.body.toggleAttribute('data-pressed', inAir() && info.presses > 0);
  which();
  if (!before) buildSetup();
  if (!before || before.stage !== info.stage) startRoom();
  linkNews();
  if (!before || before.stage !== info.stage) goSent = false;
  if (!before || before.stage !== info.stage) newStage(before && before.stage);
  const view = AIR.has(info.stage) ? 'fly' : info.stage;
  all('.view').forEach(v => v.classList.toggle('on', v.dataset.view === view));
  all('.steps li').forEach(li => li.dataset.step === STEP_OF[info.stage]
    ? li.setAttribute('aria-current', 'step') : li.removeAttribute('aria-current'));
  $('land-word').textContent = inAir() && info.presses > 0 ? 'CUT MOTORS, IT DROPS' : 'LAND';
  $('land-more').textContent = armed() ? 'Cancels. It has not taken off' : !inAir() ? 'Works once it is flying'
    : info.presses > 0 ? 'or press ENTER again' : 'or press ENTER';
  $('stop-title').textContent = info.stage === 'landing' ? (info.presses ? 'Landing gently' : 'Landing')
    : info.stage === 'flying' ? 'In the air' : 'On the ground';
  $('stop-more').textContent = !inAir() ? '' : info.presses
    ? 'A second press stops the motors and it falls.' : 'Once lands it gently. Twice cuts the motors.';
  checks(); words(); result();
  const limits = info.limits;
  $('off-limit').textContent = Math.round(limits.off_m * 100);
  $('battery-go').textContent = limits.battery_go; $('battery-land').textContent = limits.battery_land;
  all('[data-move=up],[data-move=down]').forEach(b => b.hidden = !info.can_rise);
  $('steer').hidden = !info.can_steer || info.stage !== 'flying';
  $('view').classList.toggle('grab', !$('steer').hidden || armed());
  $('go-then').textContent = plan?.box ? ', then drag the drone up' : 'to take off';
  $('armed-text').textContent = stage ? 'Grab it in the room and pull it up. It takes off once you pull it past the line.'
    : 'Grab it in the side view and pull it up past the line. It takes off there.';
  $('steer-hint').textContent = plan?.box ? (stage ? 'Grab the drone and drag it, or drag the ring on the floor to slide it. Or hold a key. ' : 'Drag it up and down in the side view, and sideways in the view from above. Or hold a key. ')
      + 'Drag it down to the floor to land it. That is a gentle landing, not the emergency stop.'
    : stage ? 'Hold a key or a button, or drag the ring on the floor. It slows down and stops when you let go.' : 'Hold a key or a button, or drag the target in the view. It slows down and stops when you let go.';
  if (info.stage !== 'flying' && !(armed() && before?.stage === 'armed')) letGo();
}
function newStage(before) {
  if (info.stage === 'asking') { $('go').value = ''; setTimeout(() => $('go').focus(), 0); }
  if (armed()) {
    document.activeElement?.blur();
    $('arm-wait').animate([{transform: 'scaleX(1)'}, {transform: 'scaleX(0)'}], {duration: info.drag_wait_s * 1000, fill: 'forwards'});
  }
  if (info.stage === 'flying') {
    document.activeElement?.blur(); trail = []; topped = false; stage?.clearTrail(); buildLive();
    if (innerWidth < 1060) closeSettings();
  }
  if (info.stage === 'listening') {
    $('wait').animate([{transform: 'scaleX(0)'}, {transform: 'scaleX(1)'}],
      {duration: info.listen_s * 1000, fill: 'forwards'});
  }
  if (info.stage === 'ready' && before) { trail = []; changed(); }
  const title = {flying: 'Flying', landing: 'Landing', over: 'It is down', blocked: 'Not flying',
                 asking: 'Checks passed. Type go to fly', armed: 'Drag the drone up to take off'}[info.stage];
  if (title) $('alert').textContent = title;
}
function item(c) {
  const li = document.createElement('li');
  if (c.ok) { li.textContent = c.name; return li; }
  li.className = 'bad';
  const b = document.createElement('b'); b.textContent = c.problem; li.append(b);
  if (c.fix) { const s = document.createElement('span'); s.className = 'fix'; s.textContent = c.fix; li.append(s); }
  return li;
}
function checks() {
  const list = info.checks || [];
  $('checks-ok').replaceChildren(...list.filter(c => c.ok).map(item));
  $('checks-bad').replaceChildren(...[...list].sort((a, b) => a.ok - b.ok).map(item));
  const bad = list.filter(c => !c.ok).length;
  $('blocked-title').textContent = bad ? `Not flying: ${bad} thing${bad > 1 ? 's' : ''} to fix` : (info.why || 'Not flying');
}
function words() {
  $('words').replaceChildren(...(info.words || []).slice(-7).reverse().map(w => {
    const li = document.createElement('li'); li.textContent = w; return li; }));
}
function result() {
  const r = info.result;
  if (!r) return;
  $('over-title').textContent = r.title;
  $('result').replaceChildren(...r.numbers.flatMap(([name, value]) => {
    const dt = document.createElement('dt'), dd = document.createElement('dd');
    dt.textContent = name; dd.textContent = value; return [dt, dd]; }));
  $('result-lines').replaceChildren(...r.lines.map(t => {
    const li = document.createElement('li'); li.textContent = t; return li; }));
}
let topped = false;            // Free flight: it finished climbing, so a hand can move it from there
let offset = null;             // this page's clock minus the program's, for smooth drawing
function onFrame(f) {
  f.here = performance.now();
  const way = f.here - f.at;
  offset = offset === null || way < offset || way > offset + 400 ? way : offset + (way - offset) * 0.002;
  frames.push(f);
  if (frames.length > 40) frames.shift();
  if (f.stage === 'flying' && plan?.box && f.g?.[2] >= plan.path[plan.path.length >> 1][2] - 0.01) topped = true;
  if (AIR.has(f.stage) && likes.shows.trail) {
    if (f.p[2] > 0.15) trail.push(f.p); if (trail.length > 1500) trail.shift();
  }
}
function onGone(text) {
  $('pretend-note').textContent = text; $('alert').textContent = text;
  document.body.dataset.gone = ''; $('stop-title').textContent = text;
}

// ---------- drawing ----------

const canvas = $('view'), ctx = canvas.getContext('2d');
let colors = {}, size = [0, 0], dpr = 1, camera = null;
function readColors() {
  const css = getComputedStyle(document.documentElement);
  for (const n of ['floor', 'panel', 'ink', 'soft', 'line', 'drone', 'goal', 'grid', 'land', 'violet', 'bad', 'real'])
    colors[n] = css.getPropertyValue('--' + n).trim();
}
new ResizeObserver(() => {
  const box = canvas.getBoundingClientRect(); dpr = Math.min(devicePixelRatio || 1, 2);
  size = [box.width, box.height]; canvas.width = box.width * dpr; canvas.height = box.height * dpr;
}).observe(canvas);

/* A moment 50 ms ago, between two frames. Waiting that little makes the motion even. */
function moment(now) {
  if (!frames.length) return null;
  const at = now - offset - 50;
  let i = frames.length - 1;
  while (i > 0 && frames[i - 1].at > at) i--;
  const b = frames[i], a = frames[i - 1];
  if (!a || b.at <= at || b.at === a.at) return b;
  const s = clamp((at - a.at) / (b.at - a.at), 0, 1), mix = (p, q) => p && q ? p.map((v, k) => v + (q[k] - v) * s) : q;
  return {...b, p: mix(a.p, b.p), g: mix(a.g, b.g), shift: mix(a.shift, b.shift)};
}
function bounds(shift) {
  const xs = plan.path.map(p => p[0]), ys = plan.path.map(p => p[1]), zs = plan.path.map(p => p[2]);
  const edge = 0.42, [dx, dy] = shift || [0, 0], box = plan.box;
  if (box) return {x0: box[0][0] - 0.15, x1: box[0][1] + 0.15, y0: box[1][0] - 0.15, y1: box[1][1] + 0.15, z1: box[2][1] + 0.15};
  return {x0: Math.min(...xs) - edge + Math.min(0, dx), x1: Math.max(...xs) + edge + Math.max(0, dx),
          y0: Math.min(...ys) - edge + Math.min(0, dy), y1: Math.max(...ys) + edge + Math.max(0, dy),
          z1: Math.max(...zs) + 0.35 + Math.max(0, shift ? shift[2] : 0)};
}
function glide(to, dt) {       // the view eases to a new size instead of jumping
  if (!camera) return camera = {...to};
  const part = matchMedia('(prefers-reduced-motion:reduce)').matches ? 1 : 1 - Math.exp(-dt / 120);
  for (const k in to) camera[k] += (to[k] - camera[k]) * part;
  return camera;
}
let top_ = null, side = null, lastDraw = 0, pictures = 0, countedAt = 0;
function line(points, color, width, dash) {
  ctx.beginPath(); points.forEach(([x, y], i) => i ? ctx.lineTo(x, y) : ctx.moveTo(x, y));
  ctx.strokeStyle = color; ctx.lineWidth = width; ctx.setLineDash(dash || []); ctx.stroke(); ctx.setLineDash([]);
}
function text(words, x, y, color, px = 13, align = 'left', weight = 500) {
  ctx.fillStyle = color; ctx.textAlign = align; ctx.textBaseline = 'middle';
  ctx.font = `${weight} ${px}px Onest,system-ui,sans-serif`; ctx.fillText(words, x, y);
}
function ring(x, y, r, color, width, dash, fill) {
  ctx.beginPath(); ctx.arc(x, y, Math.max(r, 0), 0, 7);
  if (fill) { ctx.fillStyle = fill; ctx.fill(); }
  if (width) { ctx.strokeStyle = color; ctx.lineWidth = width; ctx.setLineDash(dash || []); ctx.stroke(); ctx.setLineDash([]); }
}
function draw(now) {
  requestAnimationFrame(draw);
  const dt = now - lastDraw; lastDraw = now; pictures++;
  if (now - countedAt > 1000) {
    $('fps').textContent = window.fps = Math.round(1000 * pictures / (now - countedAt)); pictures = 0; countedAt = now;
  }
  const m = moment(now);
  if (!plan) return;
  if (stage) {
    try { drawRoom(m, now, dt); } catch (why) { console.warn(why); noRoom('The 3D view stopped working, so this is the flat one.'); }
  }
  if (!stage) { if (!size[0]) return; drawFlat(m, dt); }
  if (m) { gauges(m, now); droneNow(m.drone, now); link.drawn?.(frames[frames.length - 1].n); }
}
function drawFlat(m, dt) {
  const [W, H] = size, sideW = plan.box ? W * 0.5 : likes.shows.side && W > 420 ? Math.min(W * 0.3, 260) : 0, pad = plan.box && W < 600 ? 10 : 30;
  const air = !!m && AIR.has(m.stage), shift = m && m.shift || [0, 0, 0];
  const b = glide(bounds(air ? shift : null), dt);
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.fillStyle = colors.floor; ctx.fillRect(0, 0, W, H);

  // ---- from above. The drone's front (downwind) is up, the cooler side is left.
  const w = W - sideW - 2 * pad, h = H - 2 * pad - 22;
  const k = Math.min(w / (b.y1 - b.y0), h / (b.x1 - b.x0));
  const cx = pad + w / 2, cy = pad + 22 + h / 2, mx = (b.x0 + b.x1) / 2, my = (b.y0 + b.y1) / 2;
  const at = (x, y) => [cx - (y - my) * k, cy - (x - mx) * k];
  top_ = {back: (px, py) => [mx - (py - cy) / k, my - (px - cx) / k], k};
  ctx.save(); ctx.beginPath(); ctx.rect(0, 0, W - sideW, H); ctx.clip();
  const step = k > 260 ? 0.1 : k > 110 ? 0.25 : 0.5, [gx1, gy1] = top_.back(0, 0), [gx0, gy0] = top_.back(W - sideW, H);
  for (let x = Math.ceil(gx0 / step) * step; x < gx1; x += step) line([at(x, gy0), at(x, gy1)], colors.grid, 1);
  for (let y = Math.ceil(gy0 / step) * step; y < gy1; y += step) line([at(gx0, y), at(gx1, y)], colors.grid, 1);
  for (const mark of plan.marks || []) {
    const [x, y] = at(mark.x, mark.y), r = Math.max(9, 0.085 * k);
    line([[x - r, y - r], [x + r, y + r]], colors.soft, 5); line([[x + r, y - r], [x - r, y + r]], colors.soft, 5);
    text(mark.name, x + r + 12, y, colors.soft, 14, 'left', 600);
  }
  if (plan.flaps_x !== undefined && plan.flaps_x > gx0) {
    const [, y] = at(plan.flaps_x, 0);
    line([[0, y], [W, y]], colors.soft, 6); text('Fan wall. This app never turns it on', cx, y - 16, colors.soft, 13, 'center');
  }
  if (plan.box) {
    const [a, c] = at(plan.box[0][1], plan.box[1][1]), [e, g] = at(plan.box[0][0], plan.box[1][0]);
    line([[a, c], [e, c], [e, g], [a, g], [a, c]], colors.soft, 2, [8, 6]); text('It stays in here', a, c - 12, colors.soft, 13);
  }
  const moved = plan.path.map(p => at(p[0] + shift[0], p[1] + shift[1]));
  line(moved, colors.soft, 2.5, [2, 7]);
  if (air && trail.length > 1) {
    ctx.globalAlpha = 0.45; line(trail.map(p => at(p[0], p[1])), colors.drone, 3); ctx.globalAlpha = 1;
  }
  const p = m && (air || m.stage === 'over' || info.real) ? m.p : [...plan.start, 0];
  const [x, y] = at(p[0], p[1]);
  if (air && m.g) {
    const [a, c] = at(m.g[0], m.g[1]), limit = info.limits.off_m * k;
    ring(a, c, limit, colors.line, 1.5, [5, 6]);
    line([[a, c], [x, y]], colors.ink, 1.5); ring(a, c, drag ? 15 : 11, colors.goal, 2.5);
    line([[a - 4, c], [a + 4, c]], colors.goal, 2); line([[a, c - 4], [a, c + 4]], colors.goal, 2);
  }
  drone(x, y, Math.max(20, 0.05 * k), (m && m.yaw || 0) * Math.PI / 180);
  const bar = step * (step < 0.25 ? 5 : 2);
  line([[pad, H - 18], [pad + bar * k, H - 18]], colors.ink, 3); text(`${bar} m`, pad + bar * k + 8, H - 18, colors.ink, 13);
  text('From above', pad, 24, colors.ink, 15, 'left', 600);
  ctx.restore();

  // ---- from the side
  if (sideW) {
    const left = W - sideW, floorY = H - 44, tall = floorY - 62;
    ctx.fillStyle = colors.panel; ctx.fillRect(left, 0, sideW, H); line([[left, 0], [left, H]], colors.line, 1);
    text('From the side', left + 16, 24, colors.ink, 15, 'left', 600);
    const kz = tall / b.z1, kx = Math.min(kz, (sideW - 84) / (b.x1 - b.x0 - (plan.box ? 0 : 0.6))), up = z => floorY - z * kz;
    const over = v => left + 46 + (sideW - 62) / 2 + (v - mx) * kx;
    for (let z = 0; z <= b.z1; z += b.z1 > 1.2 ? 0.5 : 0.2) {
      line([[left + 46, up(z)], [W - 12, up(z)]], colors.grid, 1); text(z.toFixed(1), left + 38, up(z), colors.soft, 12, 'right');
    }
    line([[left + 40, floorY], [W - 10, floorY]], colors.ink, 3); text('meters up', left + 16, H - 18, colors.soft, 12);
    side = {grab: null, height: py => (floorY - py) / kz, kz, left};
    if (plan.box) {
      const [lo, hi] = plan.box[2], x0 = over(plan.box[0][0]), x1 = over(plan.box[0][1]), flying = m && m.stage === 'flying';
      line([[x0, up(hi)], [x1, up(hi)], [x1, up(lo)], [x0, up(lo)], [x0, up(hi)]], colors.soft, 2, [8, 6]);
      if (flying) {
        ctx.globalAlpha = 0.35; ctx.fillStyle = colors.land; ctx.fillRect(left + 46, up(plan.land_below), sideW - 58, floorY - up(plan.land_below)); ctx.globalAlpha = 1;
        text('Drag it down here to land', over(mx), up(plan.land_below) - 12, colors.ink, 14, 'center', 600);
      }
      if (armed()) { line([[x0, up(info.drag_up_m)], [x1, up(info.drag_up_m)]], colors.ink, 3);
        text('Pull it up past this line', over(mx), up(info.drag_up_m) - 16, colors.ink, 16, 'center', 700); }
    }
    line(plan.path.map(q => [over(q[0] + shift[0]), up(q[2] + (q[2] > 0 ? shift[2] : 0))]), colors.soft, 2.5, [2, 7]);
    if (air && m.g) ring(over(m.g[0]), up(m.g[2]), 9, colors.goal, 2.5);
    // While it's pulled up before takeoff, this is the hand, not the drone: drawn see-through.
    if (drag?.kind === 'lift') { const hy = up(Math.max(drag.now, 0)) - 4; ctx.globalAlpha = 0.45; line([[over(p[0]) - 15, hy], [over(p[0]) + 15, hy]], colors.drone, 5); ctx.globalAlpha = 1; }
    if (drag?.kind === 'side' && m.g) ring(over(m.g[0]), up(clamp(drag.now, 0, b.z1)), 15, colors.goal, 1.5, [3, 4]);
    const sx = over(p[0]), sy = up(Math.max(p[2], 0)) - 4;
    side.grab = air && m.g ? [over(m.g[0]), up(m.g[2])] : [sx, sy];
    line([[sx - 15, sy], [sx + 15, sy]], colors.drone, 5); line([[sx - 17, sy - 6], [sx - 7, sy - 6]], colors.drone, 2.5);
    line([[sx + 7, sy - 6], [sx + 17, sy - 6]], colors.drone, 2.5);
  }
  text(info.real ? 'REAL' : 'PRETEND', W - sideW - 16, 24, info.real ? colors.real : colors.violet, 15, 'right', 800);
}
function drone(x, y, r, yaw) {       // the front has the two darker motors and the pointer
  ctx.save(); ctx.translate(x, y); ctx.rotate(-yaw - Math.PI / 2);
  const a = r * 0.72;
  line([[-a, -a], [a, a]], colors.drone, r * 0.2); line([[-a, a], [a, -a]], colors.drone, r * 0.2);
  for (const [u, v] of [[a, a], [a, -a], [-a, a], [-a, -a]])
    ring(u, v, r * 0.46, colors.drone, 2.5, null, u > 0 ? colors.drone : colors.panel);
  ctx.beginPath(); ctx.moveTo(r * 1.5, 0); ctx.lineTo(r * 1.15, -r * 0.24); ctx.lineTo(r * 1.15, r * 0.24);
  ctx.fillStyle = colors.drone; ctx.fill(); ctx.restore();
}
let gaugesAt = 0;
const bar = (id, share, level) => { const e = $(id); e.style.transform = `scaleX(${clamp(share, 0, 1)})`; e.className = level || ''; };
function gauges(m, now) {
  if (now - gaugesAt < 100) return;      // numbers that change faster can't be read
  gaugesAt = now;
  const limits = info.limits, air = inAir();
  const off = air && Number.isFinite(m.off) ? m.off : 0;     // empty: the drone doesn't know
  $('off').textContent = air && !Number.isFinite(m.off) ? '?' : (off * 100).toFixed(0);
  bar('off-bar', off / limits.off_m, off > limits.off_m * 0.8 ? 'bad' : off > limits.off_m / 2 ? 'careful' : '');
  $('height').textContent = Number.isFinite(m.p[2]) ? Math.max(m.p[2], 0).toFixed(2) : '?';
  $('battery').textContent = m.v.toFixed(2);
  bar('battery-bar', (m.v - limits.battery_land + 0.05) / (4.2 - limits.battery_land + 0.05),
    m.v < limits.battery_land + 0.1 ? 'bad' : m.v < limits.battery_land + 0.25 ? 'careful' : '');
  m.s.forEach((share, i) => {
    bar(`station-${i + 1}`, share, share < 0.5 ? 'bad' : share < 0.8 ? 'careful' : '');
    $(`station-${i + 1}-text`).textContent = Math.round(share * 100) + '%';
  });
  $('doing').textContent = air ? m.doing : 'On the ground';
  $('clock').textContent = air ? info.stage === 'landing' ? 'Coming down' :
    `${Math.max(m.t, 0).toFixed(0)} s of about ${m.end.toFixed(0)} s` : 'Motors off';
  $('fly-title').textContent = m.doing; $('fly-text').textContent = air ? $('clock').textContent : '';
  $('progress').parentElement.hidden = m.stage !== 'flying';
  $('progress').style.transform = `scaleX(${clamp(m.t / m.end, 0, 1)})`;
  for (const [id, value] of Object.entries(m.live || {}))
    if (liveSliders[id] && document.activeElement !== liveSliders[id]) liveSliders[id].show(value);
  $('rate').textContent = Math.round(m.rate || 0); $('gap').textContent = Math.round(m.gap || 0);
}

// ---------- dragging the target ----------

function spotAt(event) {
  const box = canvas.getBoundingClientRect();
  return top_.back(event.clientX - box.left, event.clientY - box.top);
}
/* Free flight, in the side view. Before takeoff it only says how far the hand went up. In the
   air it says how high the person wants it. The program decides what happens. */
function grabSide(event) {
  const box = canvas.getBoundingClientRect(), x = event.clientX - box.left, y = event.clientY - box.top;
  if (!plan?.box || !side?.grab || x < side.left || event.button || !(armed() || info.stage === 'flying')) return false;
  if (Math.hypot(x - side.grab[0], y - side.grab[1]) > 70) return true;
  const f = frames[frames.length - 1], lift = armed();
  if (!lift && !topped) return true;      // still on its way up
  canvas.setPointerCapture(event.pointerId); canvas.classList.add('grabbing');
  drag = {kind: lift ? 'lift' : 'side', from: side.height(y), at: lift ? 0 : f.g[2]};
  drag.now = drag.at;
  return true;
}
function dragSide(event) {
  drag.now = drag.at + (side.height(event.clientY - canvas.getBoundingClientRect().top) - drag.from) * (drag.kind === 'lift' ? 1 : likes.feelDrag);
  if (drag.kind === 'lift') send('lift', {height: drag.now}); else steer({height: drag.now, dragged: true});
}
canvas.addEventListener('pointerdown', event => {
  if (grabSide(event)) return;
  const f = frames[frames.length - 1];
  if (!inAir() || !info.can_steer || info.stage !== 'flying' || !f?.g || event.button) return;
  const [x, y] = spotAt(event);
  if (Math.hypot(x - f.g[0], y - f.g[1]) * top_.k > 60) return;      // has to start on the target
  canvas.setPointerCapture(event.pointerId); canvas.classList.add('grabbing');
  drag = {kind: 'top', x, y, shift: f.shift.slice()};
});
canvas.addEventListener('pointermove', event => {
  if (!drag) return;
  if (drag.kind !== 'top') return dragSide(event);
  const [x, y] = spotAt(event);
  steer({drag: [drag.shift[0] + (x - drag.x) * likes.feelDrag, drag.shift[1] + (y - drag.y) * likes.feelDrag]});
});
for (const end of ['pointerup', 'pointercancel']) canvas.addEventListener(end, letGo);

// ---------- the room in 3D ----------

/* Only a picture and a place to drag. LAND, ENTER and the page check above don't use any of it. */
let stage = null, gaveUp = false, slowDraws = 0, typical = 16, spin = 0, drawnPath = '', viewName = 'room';
const VIEWS = {room: 'Room', house: 'Overview', behind: 'Behind', above: 'Above', side: 'Side'};
// Building it can hold this page still for over a second, and then the drone would land. So never in the air, or close to it.
const BUSY = new Set([...AIR, 'asking', 'armed', 'listening']);
function startRoom() {
  if (stage || hiddenRoom || gaveUp || likes.flat || !window.makeStage || !info) return;
  if (BUSY.has(info.stage)) { $('sky-note').textContent = 'The 3D room comes back once the drone is on the ground.'; return; }
  $('stage').hidden = false;
  try { stage = window.makeStage($('stage'), info.options.room); } catch (why) { console.warn(why); return noRoom("This browser can't draw the room in 3D, so this is the flat view."); }
  drawnPath = ''; stage.onView = markView; stage.theme(document.documentElement.dataset.theme, true); markView('room'); if (info.stage === 'ready' && !info.real) stage.intro(); else stage.view('room', true);
  document.body.toggleAttribute('data-room', true); $('views').hidden = false; $('sky-note').textContent = '';
}
function noRoom(why) {
  letGo(); gaveUp = !!why; stage?.stop(); stage = null; $('stage').hidden = true; $('views').hidden = true; document.body.removeAttribute('data-room');
  for (const t of all('.tag')) t.classList.remove('on');
  if (why) { $('sky-note').textContent = why; }
}
/* A canvas can't get a second start after it gave up, so the flat choice only hides the room. */
function showRoom() {
  if (likes.flat) { if (stage) { letGo(); hiddenRoom = stage; stage = null; $('stage').hidden = true; $('views').hidden = true; document.body.removeAttribute('data-room'); for (const t of all('.tag')) t.classList.remove('on'); } return; }
  if (hiddenRoom) { stage = hiddenRoom; hiddenRoom = null; $('stage').hidden = false; $('views').hidden = false; document.body.toggleAttribute('data-room', true); stage.theme(document.documentElement.dataset.theme); stage.size(); return; }
  startRoom();
}
let hiddenRoom = null;
addEventListener('stage-ready', startRoom);
addEventListener('stage-missing', () => { if (!likes.flat) $('sky-note').textContent = "The 3D room isn't on this computer, so this is the flat view."; });
$('stage').addEventListener('webglcontextlost', () => noRoom('The 3D view stopped working, so this is the flat one.'));
addEventListener('resize', () => stage?.size());
function markView(name) { viewName = name; all('#views button').forEach(b => b.setAttribute('aria-pressed', b.dataset.id === name)); }
for (const [id, name] of Object.entries(VIEWS)) { const b = document.createElement('button'); b.type = 'button'; b.dataset.id = id; b.textContent = name; b.onclick = () => { stage?.view(id); markView(id); b.blur(); }; $('views').append(b); }

// The paths count from the scout's spot and the X flights from X 1. The flaps are in both.
const across = () => plan.flaps_x === undefined ? 0 : -info.options.room.flaps - plan.flaps_x;
function spotOf(m) { const p = m && (inAir() || m.stage === 'over' || info.real) ? m.p : [...plan.start, 0], d = across(); return [p[0] + d, p[1], Math.max(p[2], 0)]; }
function goalOf(m) { const d = across(); return m?.g ? [m.g[0] + d, m.g[1], m.g[2]] : null; }
function tag(id, text, p, dx, dy) { const t = $(id), q = text && stage.spot(p); t.classList.toggle('on', !!q); if (q) { t.textContent = text; t.style.transform = `translate(${q[0] + dx}px,${q[1] + dy}px)`; } }
function drawRoom(m, now, dt) {
  const air = !!m && AIR.has(m.stage), d = across(), shift = air && m.shift || [0, 0, 0], p = spotOf(m), goal = air && goalOf(m) || p, flying = air && m.stage === 'flying';
  const key = JSON.stringify([plan.path[1], plan.path.length, plan.path[plan.path.length >> 1], plan.box, d, shift]);
  if (key !== drawnPath) { drawnPath = key; stage.path(plan.box ? [] : plan.path.map(q => [q[0] + d + shift[0], q[1] + shift[1], q[2] + (q[2] > 0 ? shift[2] : 0)])); stage.limits(plan.box); }
  // The same hand that pulled it up keeps hold of it, from where it is once it's up.
  if (drag?.kind === 'lift' && stage && drag.through && flying && topped) { const q = handAt(drag.last, goal, false); if (q) drag = {...drag, kind: 'air', from: q, through: goal, shift: m.shift.slice(), at: m.g[2]}; }
  spin += ((air ? 1 : 0) - spin) * Math.min(1, dt / 220);
  const [roll, pitch] = (m?.lean || [0, 0]).map(v => v * Math.PI / 180);
  const pulled = drag?.kind === 'lift' ? clamp(drag.now, 0, 0.4) : 0;
  stage.now({p, goal: air ? goal : [p[0], p[1], pulled], roll, pitch, yaw: (m?.yaw || 0) * Math.PI / 180, spin, flying: air, held: drag ? drag.kind === 'level' ? 'floor' : 'drone' : null, seconds: Math.min(dt, 100) / 1000, trail: likes.shows.trail, steer: info.can_steer && flying});
  stage.draw(now, dt / 1000);
  for (const n of [0, 1]) { const k = plan.marks?.[n]; tag('tag-x' + (n + 1), k?.name, k && [k.x, k.y - 0.2, 0], 0, -6); }
  const low = drag?.kind === 'air' && plan.box && drag.now < plan.box[2][0];
  tag('tag-drone', armed() ? drag ? 'Keep going' : 'Pull me up' : low ? 'Lower lands it' : '', armed() ? [p[0], p[1], 0.06 + pulled] : goal, 44, -22);
  // The drone lands if this page draws nothing for a second. So a computer that is slow at 3D goes
  // flat, which needs almost nothing: after a few slow pictures, or right away when a flight starts.
  // Numbers that reach the page late count as slow too: that is what the program looks at.
  const late = frames.length > 9 && offset !== null ? now - offset - frames[frames.length - 1].at : 0;
  slowDraws = dt < 5000 && (dt > 250 || (air || info.stage === 'asking' || armed()) && late > 300) ? slowDraws + 1 : 0; typical += (Math.min(dt, 2000) - typical) * 0.2;
  if ((slowDraws > 3 || info.stage === 'listening' && typical > 150) && !window.keepRoom) noRoom('This computer is slow at 3D, so this is the flat view.');
}
const handAt = ([x, y], through, level) => stage.hand(x, y, through, level);
$('stage').addEventListener('pointerdown', event => {
  if (!stage || event.button || !plan) return;
  const f = frames[frames.length - 1], p = spotOf(f), goal = goalOf(f) || p, flying = info.stage === 'flying' && info.can_steer && !!f?.g, on = stage.what(event.clientX, event.clientY, p, goal, flying);
  if (!on || on.kind === 'thing' || !(armed() || flying)) return;
  const level = on.kind === 'floor' || flying && !info.can_rise, lift = armed(), last = [event.clientX, event.clientY];
  if (!lift && plan.box && !topped) return;      // still on its way up
  const through = lift ? p : on.kind === 'floor' ? [goal[0], goal[1], 0] : goal, from = handAt(last, through, level); if (!from) return;
  event.stopImmediatePropagation(); stage.turning(false); $('stage').setPointerCapture(event.pointerId); $('stage').classList.add('grabbing');
  drag = {kind: lift ? 'lift' : level ? 'level' : 'air', through, from, last, at: lift ? 0 : f.g[2], now: lift ? 0 : f.g[2], shift: (f?.shift || [0, 0, 0]).slice()};
}, true);
$('stage').addEventListener('pointermove', event => {
  if (!stage || !plan) return;
  if (!drag) return event.buttons ? undefined : pointAt(event);
  drag.last = [event.clientX, event.clientY];
  const q = handAt(drag.last, drag.through, drag.kind === 'level'); if (!q) return;
  const move = q.map((v, i) => (v - drag.from[i]) * (drag.kind === 'lift' ? 1 : likes.feelDrag));
  drag.now = drag.at + move[2];
  if (drag.kind === 'lift') return send('lift', {height: drag.now});
  const wish = {drag: [drag.shift[0] + move[0], drag.shift[1] + move[1]]};
  if (drag.kind === 'air') { wish.height = drag.now; if (plan.box) wish.dragged = true; }
  steer(wish);
});
function pointAt(event) {
  const f = frames[frames.length - 1], p = spotOf(f), on = stage.what(event.clientX, event.clientY, p, goalOf(f) || p, info.stage === 'flying' && info.can_steer), t = $('tag-thing'), thing = on?.kind === 'thing';
  $('stage').classList.toggle('over', !!on && !thing && (armed() || info.stage === 'flying' && info.can_steer)); t.classList.toggle('on', thing);
  if (thing) { t.textContent = `${on.name[0].toUpperCase()}${on.name.slice(1)}, size is a guess`; t.style.transform = `translate(${Math.min(event.clientX + 16, innerWidth - 260)}px,${event.clientY + 18}px)`; }
}
$('stage').addEventListener('pointerleave', () => $('tag-thing').classList.remove('on'));
for (const end of ['pointerup', 'pointercancel']) $('stage').addEventListener(end, letGo);

// ---------- settings ----------

function keepLikes() { remember('sentinel-likes', likes); applyLikes(); }
const THEMES = {day: 'Day', night: 'Night', blueprint: 'Blueprint'};
const dark = matchMedia('(prefers-color-scheme: dark)');
function applyLikes() {
  const theme = THEMES[likes.theme] ? likes.theme : dark.matches ? 'night' : 'day';
  document.documentElement.dataset.theme = theme; readColors(); (stage || hiddenRoom)?.theme(theme);
  all('#looks button').forEach(b => b.setAttribute('aria-pressed', b.dataset.id === theme));
  all('#theme button').forEach(b => b.setAttribute('aria-pressed', b.dataset.id === likes.theme));
  all('[data-gauge]').forEach(g => g.hidden = !likes.shows[g.dataset.gauge]);
  if (!likes.shows.trail) trail = [];
  buildPad(); showRoom();
}
function buildLooks() {
  for (const [id, name] of Object.entries(THEMES)) {
    const b = document.createElement('button'), i = document.createElement('i'); b.type = 'button'; b.dataset.id = i.dataset.look = id; b.title = name; b.setAttribute('aria-label', name + ' theme');
    b.append(i); b.onclick = () => { likes.theme = id; keepLikes(); b.blur(); }; $('looks').append(b);
  }
}
dark.addEventListener('change', applyLikes);
function buildSettings() {
  $('theme').innerHTML = ''; $('shows').innerHTML = ''; $('feel').innerHTML = '';
  for (const [id, name] of [['auto', 'Same as Mac'], ...Object.entries(THEMES)]) {
    const b = document.createElement('button'); b.type = 'button'; b.dataset.id = id; b.textContent = name;
    b.onclick = () => { likes.theme = id; keepLikes(); }; $('theme').append(b);
  }
  { const l = document.createElement('label'), i = document.createElement('input'); l.className = 'toggle'; l.append('Flat view, no 3D', i); i.type = 'checkbox'; i.id = 'flat'; i.checked = likes.flat;
    i.onchange = () => { likes.flat = i.checked; keepLikes(); }; $('shows').append(l); }
  for (const [id, name] of Object.entries(SHOWS)) {
    const l = document.createElement('label'), i = document.createElement('input');
    l.className = 'toggle'; l.append(name, i); i.type = 'checkbox'; i.checked = likes.shows[id];
    i.onchange = () => { likes.shows[id] = i.checked; keepLikes(); }; $('shows').append(l);
  }
  for (const [id, name] of [['feelKeys', 'Keys and buttons'], ['feelDrag', 'Dragging']]) {
    const made = slider({id, name, unit: '×', min: id === 'feelKeys' ? 0.2 : 0.25, max: id === 'feelKeys' ? 1 : 2, step: 0.05}, likes[id],
      v => { likes[id] = v; remember('sentinel-likes', likes); });
    $('feel').append(made.row);
  }
  buildKeys();
}
let waitingFor = null;
function buildKeys(note) {
  $('keys').innerHTML = '';
  for (const [m, [name]] of Object.entries(MOVES)) {
    const d = document.createElement('div'), b = document.createElement('button');
    d.className = 'key'; d.append(name, b); b.type = 'button'; b.className = 'quiet' + (waitingFor === m ? ' waiting' : '');
    b.textContent = waitingFor === m ? 'Press a key' : keyText(likes.keys[m]);
    b.onclick = () => { waitingFor = m; buildKeys(); }; $('keys').append(d);
  }
  if (note) { const p = document.createElement('p'); p.className = 'why'; p.textContent = note; $('keys').append(p); }
}
addEventListener('keydown', event => {
  if (!waitingFor || $('settings').hidden) return;
  event.preventDefault(); event.stopImmediatePropagation();
  const name = keyName(event), move = waitingFor;
  if (['Shift', 'Control', 'Alt', 'Meta'].includes(name)) return;
  waitingFor = null;
  const taken = Object.keys(MOVES).find(m => m !== move && likes.keys[m] === name);
  if (name === 'Escape') return buildKeys();
  if (['Enter', 'Tab', ' '].includes(name) || event.ctrlKey || event.metaKey)
    return buildKeys("That key can't be used. ENTER and Ctrl+C always land, and Tab and Space work the buttons.");
  if (taken) return buildKeys(`${keyText(name)} is already used for ${MOVES[taken][0]}.`);
  likes.keys[move] = name; keepLikes(); buildKeys();
}, true);
function closeSettings() { waitingFor = null; $('settings').hidden = true; $('open-settings').setAttribute('aria-expanded', false); }
$('open-settings').addEventListener('click', () => {
  const open = $('settings').hidden;
  if (!open) return closeSettings();
  buildSettings(); applyLikes(); $('settings').hidden = false; $('open-settings').setAttribute('aria-expanded', true);
});
$('close-settings').addEventListener('click', closeSettings);
$('reset').addEventListener('click', () => { likes = likesFrom(null); keepLikes(); buildSettings(); applyLikes(); });
addEventListener('keydown', e => { if (e.key === 'Escape') closeSettings(); });

buildLooks(); applyLikes();
link.start({onInfo, onFrame, onGone});
requestAnimationFrame(draw);
