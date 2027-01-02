/* The 3D room and the drone in it. It only draws: it never decides anything about the flight, and
   stopping never depends on it.

   Meters, in X 1's own numbers: x toward the printer, y toward the side door, z up. three.js has
   y up, so a spot (x, y, z) is drawn at (x, z, -y). at() is the only place that turns them. */

import * as THREE from './lib/three.js';
import {OrbitControls} from './lib/OrbitControls.js';
import {RoundedBoxGeometry} from './lib/RoundedBoxGeometry.js';
import {RoomEnvironment} from './lib/RoomEnvironment.js';

export const at = ([x, y, z]) => new THREE.Vector3(x, z, -y);
const back = v => [v.x, -v.z, v.y];
const ease = t => 1 - (1 - t) ** 4;
const still = matchMedia('(prefers-reduced-motion: reduce)').matches;

/* day: sun through the blinds. night: lamps on. blueprint: lines only. */
const LOOKS = {
  day: {accent: '#2340e0', trail: '#2340e0', path: '#17162b', warn: '#c2410c', glow: 0, hemi: 1.5, env: 0.5, sun: 3.1, lamp: 0, top: 0.75, fill: 1.05, exposure: 1.0},
  night: {accent: '#ffc6a0', trail: '#ffc6a0', path: '#aab4ff', warn: '#ff8a5c', glow: 1, hemi: 0.95, env: 0.05, sun: 0, lamp: 1, top: 0.25, fill: 0.12, exposure: 1.1},
  blueprint: {accent: '#ffffff', trail: '#ffc6a0', path: '#ffffff', warn: '#ffc6a0', glow: 0, hemi: 1, env: 0, sun: 0, lamp: 0, top: 0, fill: 0, exposure: 1}};

export function makeStage(canvas, room, {scale = 2} = {}) {
  const renderer = new THREE.WebGLRenderer({canvas, antialias: true, alpha: true, powerPreference: 'high-performance'});
  renderer.shadowMap.enabled = true; renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.toneMapping = THREE.NeutralToneMapping;
  const scene = new THREE.Scene(), camera = new THREE.PerspectiveCamera(36, 1, 0.05, 60);
  const pmrem = new THREE.PMREMGenerator(renderer);
  scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;

  // ---------- paint and shapes ----------

  let look = LOOKS.day, lookName = 'day';
  const paints = {}, solids = [], sketch = [];      // sketch: the lines of the blueprint look
  const paint = (name, color, more = {}) => paints[name] ||= new THREE.MeshStandardMaterial({color, roughness: 0.85, ...more});
  const flat = new THREE.MeshBasicMaterial({color: '#1d34c4', toneMapped: false, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1});
  const pen = new THREE.LineBasicMaterial({color: '#ffffff', transparent: true, opacity: 0.8});
  const thinPen = new THREE.LineBasicMaterial({color: '#ffffff', transparent: true, opacity: 0.28});

  function solid(geometry, material, parent, {cast = true, edges = null, thin = false} = {}) {
    const mesh = new THREE.Mesh(geometry, material);
    mesh.castShadow = cast; mesh.receiveShadow = true; mesh.userData.paint = material;
    const lines = new THREE.LineSegments(new THREE.EdgesGeometry(edges || geometry, 28), thin ? thinPen : pen);
    lines.visible = false; mesh.add(lines); sketch.push(lines); solids.push(mesh);
    parent.add(mesh);
    return mesh;
  }
  /* A box from its edges: [[x0, x1], [y0, y1], [z0, z1]], with soft corners. */
  function box(parent, [[x0, x1], [y0, y1], [z0, z1]], material, {r = 0.012, ...more} = {}) {
    const size = [x1 - x0, z1 - z0, y1 - y0], round = Math.min(r, ...size.map(v => v / 2.05));
    const plain = new THREE.BoxGeometry(...size);
    const mesh = solid(round > 0.001 ? new RoundedBoxGeometry(...size, 3, round) : plain, material, parent, {edges: plain, ...more});
    mesh.position.copy(at([(x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2]));
    return mesh;
  }
  function tube(parent, from, to, radius, material, more) {
    const a = at(from), b = at(to), mesh = solid(new THREE.CylinderGeometry(radius, radius, a.distanceTo(b), 14), material, parent, {thin: true, ...more});
    mesh.position.lerpVectors(a, b, 0.5);
    mesh.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), b.sub(a).normalize());
    return mesh;
  }
  function drawn(size, draw, repeat) {
    const c = document.createElement('canvas'); [c.width, c.height] = size; draw(c.getContext('2d'), ...size);
    const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 8;
    if (repeat) { t.wrapS = t.wrapT = THREE.RepeatWrapping; t.repeat.set(...repeat); }
    return t;
  }
  // A soft dark patch where a thing touches the floor.
  const patch = drawn([128, 128], (c, w, h) => { const g = c.createRadialGradient(w / 2, h / 2, 0, w / 2, h / 2, w / 2);
    g.addColorStop(0, 'rgba(40,22,10,.55)'); g.addColorStop(0.55, 'rgba(40,22,10,.3)'); g.addColorStop(1, 'rgba(40,22,10,0)'); c.fillStyle = g; c.fillRect(0, 0, w, h); });
  const patches = [];
  function touch([[x0, x1], [y0, y1]], dark = 0.8, grow = 1.35) {
    const p = new THREE.Mesh(new THREE.PlaneGeometry((x1 - x0) * grow, (y1 - y0) * grow),
      new THREE.MeshBasicMaterial({map: patch, transparent: true, opacity: dark, depthWrite: false}));
    p.rotation.x = -Math.PI / 2; p.position.copy(at([(x0 + x1) / 2, (y0 + y1) / 2, 0.004])); scene.add(p); patches.push(p);
  }

  // ---------- the room ----------

  const H = room.ceiling, B = room.blank_x, C = room.corner_x, F = room.far_x, D = room.desk_y, S = room.side_y, O = room.wide_y;
  const wallPaint = paint('wall', '#f4eee4', {roughness: 0.95}), trim = paint('trim', '#fffdf9', {roughness: 0.55});
  const carpet = drawn([512, 512], (c, w, h) => {
    c.fillStyle = '#d9c8b4'; c.fillRect(0, 0, w, h);
    for (let n = 0; n < 26000; n++) { const v = Math.random(); c.fillStyle = v < 0.5 ? `rgba(120,92,66,${0.05 + v * 0.16})` : `rgba(255,246,232,${(v - 0.5) * 0.3})`;
      c.fillRect(Math.random() * w, Math.random() * h, 1 + Math.random() * 2, 1 + Math.random() * 3); } }, [1.6, 1.6]);
  const outline = [[B, D], [F, D], [F, O], [C, O], [C, S], [B, S]];
  const shape = new THREE.Shape(outline.map(([x, y]) => new THREE.Vector2(x, y)));
  const floor = solid(new THREE.ShapeGeometry(shape), paint('carpet', '#ffffff', {map: carpet, bumpMap: carpet, bumpScale: 1.2, roughness: 1}), scene, {cast: false});
  floor.rotation.x = -Math.PI / 2;
  const slab = solid(new THREE.ExtrudeGeometry(shape, {depth: 0.09, bevelEnabled: false}), paint('slab', '#e9dccb'), scene, {cast: false});
  slab.rotation.x = -Math.PI / 2; slab.position.y = -0.095;

  /* Each wall is a group that leaves when the camera stands behind it, so you always look in. */
  const walls = [];
  function wall(x0, y0, x1, y1, inward) {
    const group = new THREE.Group(), t = 0.08, along = x0 === x1;
    const out = [-inward[0] * t, -inward[1] * t];
    const sides = (from, to, extra) => from === to ? (extra < 0 ? [from + extra, from] : [from, from + extra]) : [Math.min(from, to), Math.max(from, to)];
    box(group, [sides(x0, x1, out[0]), sides(y0, y1, out[1]), [0, H]], wallPaint, {r: 0, cast: false});
    const b = [inward[0] * 0.014, inward[1] * 0.014];
    box(group, [sides(x0, x1, b[0]), sides(y0, y1, b[1]), [0, 0.09]], trim, {r: 0.004, cast: false, thin: true});
    scene.add(group);
    walls.push({group, spot: at([x0, y0, 0]), inward: at([...inward, 0]), along});
    return group;
  }
  const blank = wall(B, D, B, S, [1, 0]), desk = wall(B, D, F, D, [0, 1]), far = wall(F, D, F, O, [-1, 0]);
  const side = wall(B, S, C, S, [0, -1]), step = wall(C, S, C, O, [1, 0]), wide = wall(C, O, F, O, [0, -1]);
  const ceiling = new THREE.Mesh(new THREE.ShapeGeometry(shape), paint('ceiling', '#fbf7f0', {side: THREE.BackSide, roughness: 1}));
  ceiling.rotation.x = -Math.PI / 2; ceiling.position.y = H; ceiling.userData.paint = ceiling.material; solids.push(ceiling);
  const above = new THREE.Group(); above.add(ceiling); scene.add(above);

  const brass = paint('brass', '#c9a24e', {metalness: 0.85, roughness: 0.3}), metal = paint('metal', '#b9b6b0', {metalness: 0.8, roughness: 0.35});
  const dark = paint('dark', '#24222b', {roughness: 0.55}), white = paint('white', '#fbf8f2', {roughness: 0.5});
  const wood = paint('wood', '#a9683a', {roughness: 0.6}), cherry = paint('cherry', '#4a2018', {roughness: 0.4}), pine = paint('pine', '#deb98a', {roughness: 0.75});
  const glow = (name, color) => paint(name, color, {emissive: color, emissiveIntensity: 1});

  function door(group, facing, [a0, a1], top) {        // a flat door with a frame, on a wall at x or y
    const [axis, wallAt, way] = facing, put = (a, z, deep, m, r) => box(group, axis === 'x'
      ? [[Math.min(wallAt, wallAt + way * deep), Math.max(wallAt, wallAt + way * deep)], a, z] : [a, [Math.min(wallAt, wallAt + way * deep), Math.max(wallAt, wallAt + way * deep)], z], m, {r, cast: false});
    put([a0 - 0.07, a0], [0, top + 0.07], 0.035, trim, 0.006); put([a1, a1 + 0.07], [0, top + 0.07], 0.035, trim, 0.006); put([a0 - 0.07, a1 + 0.07], [top, top + 0.07], 0.035, trim, 0.006);
    put([a0, a1], [0.01, top], 0.018, white, 0.004);
    const gap = (a1 - a0) * 0.16;
    for (const z of [[0.18, 0.92], [1.08, top - 0.16]]) for (const a of [[a0 + gap, (a0 + a1) / 2 - 0.035], [(a0 + a1) / 2 + 0.035, a1 - gap]]) put(a, z, 0.026, white, 0.008);
    const k = a1 - 0.07, knob = solid(new THREE.SphereGeometry(0.032, 20, 14), metal, group, {thin: true, cast: false});
    knob.position.copy(at(axis === 'x' ? [wallAt + way * 0.065, k, 0.95] : [k, wallAt + way * 0.065, 0.95]));
  }
  const f = v => v / 100 - room.flaps;                // "cm from the flaps" into X 1's numbers
  door(blank, ['x', B, 1], [-2.0 + 0.06, -1.15], 2.05); door(side, ['y', S, -1], [f(280), f(360)], 2.05);

  // The closet: two mirrors in a brass frame. Covered with a sheet when flying, so it's drawn soft.
  const mirror = paint('mirror', '#dfe6ea', {metalness: 0.9, roughness: 0.16});
  box(blank, [[B, B + 0.02], [0.62, S - 0.02], [0.03, H - 0.08]], mirror, {r: 0, cast: false});
  for (const y of [0.6, 1.33, S - 0.03]) box(blank, [[B, B + 0.04], [y, y + 0.03], [0, H - 0.05]], brass, {r: 0.004, cast: false});
  box(blank, [[B, B + 0.06], [0.6, S], [H - 0.09, H - 0.02]], brass, {r: 0.004, cast: false}); box(blank, [[B, B + 0.05], [0.6, S], [0, 0.03]], brass, {r: 0.004, cast: false});

  // The sliding door with its blinds, and two windows.
  const sky = glow('sky', '#fff4de'), slat = paint('slat', '#fffaf0', {roughness: 0.7, side: THREE.DoubleSide});
  const g0 = f(360), g1 = f(570);
  box(desk, [[g0, g1], [D, D + 0.01], [0.02, 2.08]], sky, {r: 0, cast: false});
  for (let n = 0; n <= 20; n++) { const x = g0 + 0.05 + n * (g1 - g0 - 0.1) / 20, s = box(desk, [[x - 0.042, x + 0.042], [D + 0.055, D + 0.059], [0.04, 2.1]], slat, {r: 0, thin: true}); s.rotation.y = 0.85; }
  box(desk, [[g0 - 0.06, g1 + 0.06], [D, D + 0.11], [2.09, 2.19]], white, {r: 0.012});
  for (const [y0, y1] of [[-1.0, 0.25], [1.65, 2.9]]) {
    box(far, [[F - 0.01, F], [y0, y1], [0.8, 2.05]], sky, {r: 0, cast: false});
    for (let z = 0.84; z < 2.04; z += 0.055) box(far, [[F - 0.045, F - 0.02], [y0 + 0.01, y1 - 0.01], [z, z + 0.006]], slat, {r: 0, cast: false, thin: true});
    for (const [a, b2, c, d] of [[y0 - 0.06, y1 + 0.06, 0.74, 0.8], [y0 - 0.06, y1 + 0.06, 2.05, 2.11], [y0 - 0.06, y0, 0.74, 2.11], [y1, y1 + 0.06, 0.74, 2.11]]) box(far, [[F - 0.035, F], [a, b2], [c, d]], trim, {r: 0.005, cast: false});
  }
  // Ceiling lamps
  const bowl = glow('bowl', '#fff1da'), lamps = [];
  for (const [x, y] of [[0.3, 0], [2.3, 0.1], [4.6, 0.2], [5.2, 2.2]]) {
    const b = solid(new THREE.SphereGeometry(0.17, 32, 16, 0, Math.PI * 2, Math.PI * 0.56, Math.PI * 0.44), bowl, above, {cast: false, thin: true}); b.scale.y = 0.72; b.position.copy(at([x, y, H - 0.01]));
    const r = solid(new THREE.CylinderGeometry(0.175, 0.15, 0.04, 32), metal, above, {cast: false, thin: true}); r.position.copy(at([x, y, H - 0.03]));
    const l = new THREE.PointLight('#ffcf9a', 0, 6, 1.7); l.position.copy(at([x, y, H - 0.35])); scene.add(l); lamps.push(l);
  }

  // Corners are a little darker, along the floor and up each wall.
  const fade = drawn([8, 64], (c, w, h) => { const g = c.createLinearGradient(0, 0, 0, h); g.addColorStop(0, 'rgba(60,34,18,0)'); g.addColorStop(1, 'rgba(60,34,18,.34)'); c.fillStyle = g; c.fillRect(0, 0, w, h); });
  for (let n = 0; n < outline.length; n++) { const [a, b] = [outline[n], outline[(n + 1) % outline.length]], w = walls.find(k => k.group === [desk, far, wide, step, side, blank][n]), long = Math.hypot(b[0] - a[0], b[1] - a[1]);
    for (const up of [true, false]) { const m = new THREE.Mesh(new THREE.PlaneGeometry(long, up ? 0.9 : 0.55), new THREE.MeshBasicMaterial({map: fade, transparent: true, depthWrite: false, opacity: up ? 0.5 : 1}));
      const mid = at([(a[0] + b[0]) / 2, (a[1] + b[1]) / 2, 0]), h = new THREE.Group(); h.position.copy(mid).addScaledVector(w.inward, up ? 0.004 : 0); h.lookAt(mid.clone().addScaledVector(w.inward, 9)); h.position.y = up ? 0 : 0.003;
      if (up) m.position.y = 0.45; else { m.position.z = 0.275; m.rotation.set(-Math.PI / 2, 0, 0); m.scale.y = -1; m.material.side = THREE.DoubleSide; } h.add(m); (up ? w.group : scene).add(h); patches.push(m); } }

  // ---------- furniture. Every size here is a guess from photos ----------

  const things = [];                                   // {name, box, sure}: what can be in the way
  function thing(name, x, y, h, draw, more = {}) {
    const known = room.furniture?.[name.slice(4)];      // from the settings, so the picture follows them
    if (room.furniture && more.measured !== false && !known) return null;
    if (known) [x, y, h] = [known[0].map(v => v * 100), known[1].map(v => v * 100), known[2] * 100];
    const g = new THREE.Group(), X = x.map(f), Y = y.map(v => v / 100); g.name = name; scene.add(g);
    draw(g, X, Y, h / 100); if (more.touch !== false) touch([X, Y]);
    g.traverse(o => { o.userData.thing = name; }); things.push({name, box: [X, Y, [more.low || 0, h / 100]]});
    return g;
  }
  thing('the desk', [240, 380], [-203, -135], 70, (g, [a, b], [c, d], h) => {
    box(g, [[a, b], [c, d], [h - 0.035, h]], dark, {r: 0.015});
    for (const x of [a + 0.12, b - 0.18]) { box(g, [[x, x + 0.07], [(c + d) / 2 - 0.04, (c + d) / 2 + 0.04], [0.04, h - 0.03]], dark); box(g, [[x, x + 0.07], [c + 0.05, d - 0.03], [0, 0.035]], dark); }
    box(g, [[a + 0.45, a + 0.9], [d - 0.24, d - 0.09], [h, h + 0.018]], paint('key', '#4b4955')); box(g, [[a + 0.98, a + 1.04], [d - 0.2, d - 0.1], [h, h + 0.03]], paint('key'), {r: 0.015});
  });
  const screen = new THREE.MeshStandardMaterial({color: '#0b0d22', emissive: '#ffffff', emissiveIntensity: 0.9, roughness: 0.3, emissiveMap: drawn([512, 288], (c, w, h) => {
    const g = c.createLinearGradient(0, 0, w, h); g.addColorStop(0, '#2340e0'); g.addColorStop(1, '#11164a'); c.fillStyle = g; c.fillRect(0, 0, w, h);
    c.fillStyle = '#ffc6a0'; c.beginPath(); c.arc(w * 0.74, h * 0.45, 58, 0, 7); c.fill(); c.fillStyle = 'rgba(255,255,255,.75)'; [210, 150, 180, 96, 130].forEach((v, n) => c.fillRect(40, 62 + n * 34, v, 11)); })});
  thing('the monitors', [245, 372], [-190, -170], 128, (g, [a, b], [c, d], h) => {
    const mid = (a + b) / 2;
    [[a, mid - 0.01, 0.13], [mid + 0.01, b, -0.13]].forEach(([p, q, turn]) => {
      const m = new THREE.Group(); m.position.copy(at([(p + q) / 2, (c + d) / 2, h - 0.19])); m.rotation.y = turn + Math.PI; g.add(m);
      const wide = q - p, body = solid(new RoundedBoxGeometry(wide, 0.37, 0.03, 3, 0.012), dark, m, {edges: new THREE.BoxGeometry(wide, 0.37, 0.03)});
      const s = solid(new THREE.PlaneGeometry(wide - 0.025, 0.345), screen, m, {cast: false}); s.position.z = -0.0165; s.rotation.y = Math.PI; body.position.z = 0;
    });
    tube(g, [mid, c + 0.05, 0.7], [mid, c + 0.05, h - 0.18], 0.02, dark); box(g, [[mid - 0.16, mid + 0.16], [c, c + 0.2], [0.7, 0.715]], dark);
  }, {touch: false, low: 0.7});
  thing('the desk chair', [285, 345], [-120, -60], 95, (g, [a, b], [c, d]) => {
    const x = (a + b) / 2, y = (c + d) / 2, cloth = paint('cloth', '#8b8792', {roughness: 0.95});
    for (let n = 0; n < 5; n++) { const t = n * Math.PI * 0.4, e = [x + 0.28 * Math.cos(t), y + 0.28 * Math.sin(t), 0.06]; tube(g, [x, y, 0.1], e, 0.018, dark); const w = solid(new THREE.SphereGeometry(0.03, 14, 10), dark, g, {thin: true}); w.position.copy(at([e[0], e[1], 0.03])); }
    tube(g, [x, y, 0.1], [x, y, 0.45], 0.025, metal); box(g, [[x - 0.25, x + 0.25], [y - 0.24, y + 0.24], [0.44, 0.52]], cloth, {r: 0.035});
    const r = box(g, [[x - 0.23, x + 0.23], [y + 0.22, y + 0.28], [0.6, 1.0]], cloth, {r: 0.028}); r.rotation.x = 0.13; tube(g, [x, y + 0.2, 0.48], [x, y + 0.27, 0.7], 0.018, dark);
    for (const s of [-0.28, 0.28]) { tube(g, [x + s, y + 0.1, 0.5], [x + s, y + 0.1, 0.68], 0.014, dark); box(g, [[x + s - 0.03, x + s + 0.03], [y - 0.14, y + 0.15], [0.67, 0.7]], dark); }
  }, {measured: false});
  thing('the bed', [445, 655], [125, 348], 60, (g, [a, b], [c, d]) => {
    const quilt = paint('quilt', '#8fa695', {roughness: 1}), throwPaint = paint('throw', '#b9b3b6', {roughness: 1});
    box(g, [[a, b], [c, d], [0.1, 0.34]], cherry, {r: 0.02}); box(g, [[a - 0.02, b + 0.02], [c - 0.05, c + 0.02], [0, 0.5]], cherry, {r: 0.02});
    box(g, [[a + 0.05, b - 0.05], [c + 0.03, d - 0.02], [0.3, 0.57]], quilt, {r: 0.09});
    box(g, [[a + 0.02, b - 0.02], [c + 0.04, c + 0.95], [0.36, 0.615]], throwPaint, {r: 0.1});
    for (const x of [a + 0.16, (a + b) / 2 + 0.08]) { const p = box(g, [[x, x + 0.78], [d - 0.52, d - 0.08], [0.55, 0.72]], white, {r: 0.08}); p.rotation.x = -0.14; }
  });
  thing('the headboard', [443, 657], [348, 360], 140, (g, [a, b], [c, d], h) => {
    box(g, [[a, b], [c, d], [0, h - 0.08]], cherry, {r: 0.02}); tube(g, [a, c + 0.05, h - 0.07], [b, c + 0.05, h - 0.07], 0.07, cherry);
    for (const n of [0, 1]) { const w = (b - a) / 2; box(g, [[a + n * w + 0.1, a + (n + 1) * w - 0.1], [c - 0.015, c + 0.01], [0.66, h - 0.24]], cherry, {r: 0.012}); }
  }, {touch: false});
  thing('the cooler', [375, 417], [175, 207], 91, (g, [a, b], [c, d], h) => {
    box(g, [[a, b], [c, d], [0.06, h]], white, {r: 0.045}); box(g, [[a + 0.05, b - 0.05], [c - 0.006, c + 0.02], [0.5, 0.8]], dark, {r: 0.01});
    for (let z = 0.53; z < 0.79; z += 0.045) box(g, [[a + 0.06, b - 0.06], [c - 0.016, c], [z, z + 0.014]], white, {r: 0.004});
    for (const x of [a + 0.06, b - 0.06]) for (const y of [c + 0.05, d - 0.05]) { const w = solid(new THREE.SphereGeometry(0.03, 12, 10), dark, g, {thin: true}); w.position.copy(at([x, y, 0.03])); }
  });
  thing('the dresser', [650, 713], [-30, 55], 82, (g, [a, b], [c, d], h) => {
    box(g, [[a, b], [c, d], [0.03, h]], white, {r: 0.012});
    for (let n = 0; n < 4; n++) { const z = 0.07 + n * 0.187; box(g, [[a - 0.014, a + 0.01], [c + 0.02, d - 0.02], [z, z + 0.172]], white, {r: 0.008}); tube(g, [a - 0.028, (c + d) / 2 - 0.07, z + 0.125], [a - 0.028, (c + d) / 2 + 0.07, z + 0.125], 0.006, metal); }
  });
  thing('the printer', [655, 705], [-22, 30], 108, (g, [a, b], [c, d]) => {
    box(g, [[a, b], [c, d], [0.82, 1.04]], white, {r: 0.03}); box(g, [[a - 0.006, a + 0.05], [c + 0.05, d - 0.05], [0.86, 0.95]], dark, {r: 0.01}); box(g, [[a + 0.04, b - 0.02], [c + 0.04, d - 0.04], [1.03, 1.06]], dark, {r: 0.012});
  }, {touch: false, low: 0.82, measured: false});
  thing('the bookshelf', [570, 690], [-202, -152], 125, (g, [a, b], [c, d], h) => {
    for (const x of [a, (a + b) / 2 - 0.015, b - 0.03]) box(g, [[x, x + 0.03], [c, d], [0, h]], wood, {r: 0.005});
    for (const z of [0.03, 0.42, 0.82, h - 0.03]) box(g, [[a, b], [c, d], [z, z + 0.03]], wood, {r: 0.005});
    box(g, [[a, b], [c, c + 0.015], [0, h]], wood, {r: 0});
    const spines = ['#2340e0', '#ffc6a0', '#fffdf9', '#11164a', '#c9744a', '#8fa695'];
    [[0, 0.45, 11], [0, 0.85, 8], [1, 0.45, 9], [1, 0.06, 7]].forEach(([half, z, count], k) => { let x = a + 0.05 + half * (b - a) / 2;
      for (let n = 0; n < count; n++) { const w = 0.022 + ((n * 7 + k * 3) % 5) * 0.006, t = 0.2 + ((n * 5 + k) % 6) * 0.02; box(g, [[x, x + w], [c + 0.05, c + 0.25], [z, z + t]], paint('book' + (n * 3 + k) % 6, spines[(n * 3 + k) % 6]), {r: 0.003, thin: true}); x += w + 0.003; } });
  });
  thing('the treadmill', [10, 150], [-195, -150], 15, (g, [a, b], [c, d], h) => {
    box(g, [[a, b], [c, d], [0.03, h - 0.02]], dark, {r: 0.02}); box(g, [[a + 0.16, b - 0.03], [c + 0.05, d - 0.05], [h - 0.03, h - 0.012]], paint('belt', '#3a3842', {roughness: 1}), {r: 0.004});
    for (const y of [c, d - 0.045]) box(g, [[a + 0.14, b], [y, y + 0.045], [h - 0.04, h]], metal, {r: 0.01}); box(g, [[a, a + 0.16], [c, d], [h - 0.05, h + 0.03]], dark, {r: 0.03});
  });
  const shade = glow('shade', '#fff0dc');
  thing('the floor lamp', [212, 242], [-150, -120], 150, (g, [a, b], [c, d], h) => {
    const x = (a + b) / 2, y = (c + d) / 2; const base = solid(new THREE.CylinderGeometry(0.14, 0.15, 0.025, 36), metal, g, {thin: true}); base.position.copy(at([x, y, 0.013]));
    tube(g, [x, y, 0], [x, y, h], 0.011, metal);
    for (const [dx, dy, z] of [[0.16, 0.06, 1.38], [-0.15, 0.05, 1.18]]) { tube(g, [x, y, z + 0.02], [x + dx, y + dy, z], 0.007, metal); const s = solid(new THREE.SphereGeometry(0.105, 28, 18, 0, Math.PI * 2, 0, Math.PI * 0.62), shade, g, {thin: true}); s.position.copy(at([x + dx, y + dy, z])); s.rotation.z = -dx * 2; }
  }, {measured: false});
  const reading = new THREE.PointLight('#ffb877', 0, 4.5, 1.6); reading.position.copy(at([f(228), -1.2, 1.25])); scene.add(reading);

  // The fan wall is not in the room now. This is where it is planned to go.
  const fans = new THREE.Group(); fans.visible = false; scene.add(fans);
  { const x = -room.flaps, z0 = 0.95 - 0.35; box(fans, [[x - 0.45, x + 0.16], [-0.61, 0.61], [0, 0.018]], pine);
    for (const y of [-0.53, 0.5]) { box(fans, [[x - 0.3, x], [y, y + 0.02], [0.1, 1.32]], pine, {r: 0.004}); box(fans, [[x - 0.32, x - 0.27], [y, y + 0.04], [0, 1.32]], pine, {r: 0.004}); }
    for (const z of [z0 - 0.05, z0 + 0.7]) box(fans, [[x - 0.32, x - 0.28], [-0.53, 0.53], [z, z + 0.05]], pine, {r: 0.004});
    for (let r = 0; r < 5; r++) for (let c = 0; c < 7; c++) { const y = -0.49 + (c + 0.5) * 0.14, z = z0 + (r + 0.5) * 0.14;
      const ring = solid(new THREE.TorusGeometry(0.063, 0.007, 10, 30), dark, fans, {thin: true}); ring.rotation.y = Math.PI / 2; ring.position.copy(at([x - 0.28, y, z]));
      for (let b = 0; b < 5; b++) { const p = solid(new THREE.BoxGeometry(0.004, 0.056, 0.026), dark, fans, {cast: false, thin: true}); p.position.copy(at([x - 0.28, y, z])); p.rotation.set(b * Math.PI * 0.4, 0.5, 0, 'XYZ'); p.translateY(0.03); } } }

  // Base stations, each turned the way the app says it looks, and the two X's.
  const stations = room.stations.map(s => {
    const g = new THREE.Group(); g.position.copy(at(s.at)); scene.add(g); g.lookAt(at(s.at.map((v, i) => v + s.aim[i])));
    solid(new RoundedBoxGeometry(0.075, 0.075, 0.065, 4, 0.012), dark, g, {edges: new THREE.BoxGeometry(0.075, 0.075, 0.065)});
    g.traverse(o => { o.castShadow = false; }); const face = solid(new THREE.PlaneGeometry(0.06, 0.06), paint('face', '#0b0a12', {roughness: 0.08, metalness: 0.4}), g, {cast: false}); face.position.z = 0.0335;
    const led = new THREE.Mesh(new THREE.SphereGeometry(0.007, 10, 8), new THREE.MeshBasicMaterial({color: '#35d07f'})); led.position.set(0.02, -0.026, 0.035); g.add(led);
    const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(), new THREE.Vector3()]), new THREE.LineDashedMaterial({transparent: true, opacity: 0.5, dashSize: 0.06, gapSize: 0}));
    line.frustumCulled = false; line.visible = false; scene.add(line);
    return {...s, line, blocked: null};
  });
  const tape = new THREE.MeshBasicMaterial({color: '#2340e0', toneMapped: false});
  for (const [x, y] of room.marks) for (const t of [0.785, -0.785]) { const m = new THREE.Mesh(new THREE.PlaneGeometry(0.24, 0.03), tape); m.rotation.set(-Math.PI / 2, 0, t); m.position.copy(at([x, y, 0.006])); m.receiveShadow = true; scene.add(m); }

  // ---------- light ----------

  const hemi = new THREE.HemisphereLight('#fff6e8', '#c9a98a', 1), sun = new THREE.DirectionalLight('#ffe2bd', 1), top = new THREE.DirectionalLight('#fff3e2', 1);
  sun.position.copy(at([5.6, -7.2, 4.4])); sun.target.position.copy(at([1.9, 0.1, 0])); top.position.copy(at([1.2, 0.9, 6])); top.target.position.copy(at([1.6, 0, 0]));
  for (const [l, half] of [[sun, 4.6], [top, 5]]) { l.castShadow = true; l.shadow.mapSize.set(2048, 2048); Object.assign(l.shadow.camera, {left: -half, right: half, top: half, bottom: -half, near: 0.5, far: 20}); l.shadow.normalBias = 0.02; l.shadow.radius = 5; scene.add(l, l.target); }
  // Light that bounces off the walls, so no side of the room is ever black.
  const fill = new THREE.DirectionalLight('#fff4e6', 1); fill.position.copy(at([-4, -1.2, 2.6])); fill.target.position.copy(at([4, 0.6, 0.8])); scene.add(fill, fill.target);
  // The desk wall itself is drawn without a shadow. These unseen pieces let sun in through the glass only.
  const unseen = new THREE.MeshBasicMaterial({colorWrite: false, depthWrite: false});
  for (const [x0, x1, z0, z1] of [[B - 1, g0, 0, H], [g1, F + 2, 0, H], [g0, g1, 2.08, H]]) { const m = new THREE.Mesh(new THREE.BoxGeometry(x1 - x0, z1 - z0, 0.06), unseen); m.position.copy(at([(x0 + x1) / 2, D - 0.06, (z0 + z1) / 2])); m.castShadow = true; m.layers.set(0); scene.add(m); }

  // ---------- the drone ----------

  const drone = new THREE.Group(), body = new THREE.Group(), props = []; scene.add(drone); drone.add(body); body.scale.setScalar(scale);
  { const board = paint('board', '#15141d', {roughness: 0.4}), part = (w, h, d, x, y, z, m, r = 0.002) => { const p = solid(new RoundedBoxGeometry(w, h, d, 3, Math.min(r, h / 2.1)), m, body, {edges: new THREE.BoxGeometry(w, h, d)}); p.position.set(x, y, z); return p; };
    part(0.034, 0.003, 0.034, 0, 0.012, 0, board); part(0.032, 0.0075, 0.021, 0, 0.0185, 0, paint('battery', '#c8ccd6', {metalness: 0.4, roughness: 0.4}), 0.003);
    part(0.029, 0.0025, 0.029, 0, 0.0255, 0, board); for (const [x, z] of [[0.009, 0.009], [-0.009, 0.009], [0.009, -0.009], [-0.009, -0.009]]) part(0.0045, 0.0015, 0.0045, x, 0.0275, z, paint('chip', '#5f6ff0', {metalness: 0.3, roughness: 0.2}), 0.0004);
    for (let n = 0; n < 4; n++) { const t = Math.PI / 4 + n * Math.PI / 2, x = 0.046 * Math.cos(t), z = 0.046 * Math.sin(t), front = x > 0;
      const arm = part(0.044, 0.003, 0.0075, x * 0.56, 0.012, z * 0.56, board); arm.rotation.y = -t;
      const mount = solid(new THREE.CylinderGeometry(0.0052, 0.0052, 0.02, 18), white, body, {thin: true}); mount.position.set(x, 0.011, z);
      const foot = solid(new THREE.ConeGeometry(0.004, 0.009, 12), white, body, {thin: true}); foot.rotation.x = Math.PI; foot.position.set(x, 0.0045, z);
      const motor = solid(new THREE.CylinderGeometry(0.0037, 0.0037, 0.019, 18), metal, body, {thin: true}); motor.position.set(x, 0.0145, z);
      const prop = new THREE.Group(); prop.position.set(x, 0.0255, z); body.add(prop);
      const bladePaint = front ? paint('propFront', '#2340e0', {roughness: 0.35}) : paint('propBack', '#ff9d6b', {roughness: 0.35});
      for (const s of [0, Math.PI]) { const b = solid(new THREE.BoxGeometry(0.0225, 0.0008, 0.0058), bladePaint, prop, {thin: true}); b.rotation.set(0.25, s, 0, 'YXZ'); b.translateX(0.0115); }
      const blur = new THREE.Mesh(new THREE.CircleGeometry(0.0235, 40), new THREE.MeshBasicMaterial({color: bladePaint.color, transparent: true, opacity: 0, side: THREE.DoubleSide, depthWrite: false})); blur.rotation.x = -Math.PI / 2; prop.add(blur);
      props.push({prop, blur, way: n % 2 ? 1 : -1});
      const led = new THREE.Mesh(new THREE.SphereGeometry(0.0018, 8, 6), new THREE.MeshBasicMaterial({color: front ? '#7ce7a4' : '#6b8bff'})); led.position.set(x * 0.36, 0.0145, z * 0.36); body.add(led); } }
  const lit = new THREE.PointLight('#8ea2ff', 0, 1.6, 2); drone.add(lit);

  // Around the drone: where it's asked to be, the 0.30 m it may be off, its line to the floor, its trail.
  const clear = (color, opacity) => new THREE.MeshBasicMaterial({color, transparent: true, opacity, side: THREE.DoubleSide, depthWrite: false, toneMapped: false});
  const halo = new THREE.Mesh(new THREE.RingGeometry(0.135, 0.145, 72), clear('#2340e0', 0.9)), limit = new THREE.Mesh(new THREE.RingGeometry(0.297, 0.3, 96), clear('#2340e0', 0.35));
  halo.material.depthTest = false; halo.renderOrder = 5;
  const puck = new THREE.Group(), puckFill = new THREE.Mesh(new THREE.CircleGeometry(0.13, 64), clear('#2340e0', 0.14)), puckRing = new THREE.Mesh(new THREE.RingGeometry(0.13, 0.142, 72), clear('#2340e0', 0.9));
  puck.add(puckFill, puckRing); puck.rotation.x = -Math.PI / 2; puck.position.y = 0.012; limit.rotation.x = -Math.PI / 2;
  const arrows = new THREE.Group(); for (let n = 0; n < 4; n++) { const a = new THREE.Mesh(new THREE.CircleGeometry(0.02, 3), puckRing.material); a.position.set(Math.cos(n * Math.PI / 2) * 0.18, Math.sin(n * Math.PI / 2) * 0.18, 0); a.rotation.z = n * Math.PI / 2; arrows.add(a); } puck.add(arrows);
  const string = new THREE.Mesh(new THREE.CylinderGeometry(0.0022, 0.0022, 1, 6), clear('#2340e0', 0.45)); scene.add(halo, limit, puck, string);
  const beads = (count, size, color) => { const m = new THREE.InstancedMesh(new THREE.SphereGeometry(size, 10, 8), new THREE.MeshBasicMaterial({color}), count); m.count = 0; m.frustumCulled = false; scene.add(m); return m; };
  const trail = beads(150, 0.0095, '#2340e0'), path = beads(420, 0.0065, '#17162b'), past = [];
  const boxLines = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(1, 1, 1)), new THREE.LineDashedMaterial({color: '#2340e0', dashSize: 0.05, gapSize: 0.035, transparent: true, opacity: 0.7})); boxLines.visible = false; scene.add(boxLines);

  // ---------- camera ----------

  const controls = new OrbitControls(camera, canvas);
  Object.assign(controls, {enableDamping: true, dampingFactor: 0.07, minDistance: 0.5, maxDistance: 13, maxPolarAngle: Math.PI * 0.495, zoomSpeed: 0.7, rotateSpeed: 0.6, panSpeed: 0.6});
  const pose = {from: null}, D0 = [0, 0, 0]; let follow = null, here = D0, viewName = 'room';
  const narrow = () => camera.aspect < 0.9;
  const VIEWS = {
    room: p => narrow() ? [[-4.7, -1.5, 3.7], [0.9, 0.1, 0.35]] : [[-2.85, -1.75, 1.72], [0.85, 0.34, 0.47]],
    house: () => narrow() ? [[-6.5, -7, 8.5], [2.2, 0.5, 0]] : [[-3.4, -6.3, 5.9], [2.2, 0.4, 0.2]],
    behind: p => [[p[0] - 1.5, p[1], p[2] + 0.6], [p[0] + 0.9, p[1], p[2] + 0.02]],
    above: () => narrow() ? [[0.5, -0.01, 8], [0.52, 0, 0]] : [[0.95, 0.0, 5.3], [0.97, 0, 0]],
    side: p => [[p[0], -2.9, Math.max(p[2], 0.5) + 0.12], [p[0], 0, Math.max(p[2], 0.5)]]};
  function view(name, quick = false, seconds = 1.1) {
    viewName = name; follow = name === 'behind' || name === 'side' ? name : null;
    const [eye, to] = VIEWS[name](here).map(at);
    if (quick || still) { camera.position.copy(eye); controls.target.copy(to); controls.update(); pose.from = null; return; }
    Object.assign(pose, {from: camera.position.clone(), look: controls.target.clone(), eye, to, start: performance.now(), ms: seconds * 1000});
  }
  controls.addEventListener('start', () => { pose.from = null; follow = null; if (viewName !== 'room') { viewName = 'free'; } api.onView?.(viewName); });

  function size() {
    const w = canvas.clientWidth || 1, h = canvas.clientHeight || 1;
    renderer.setPixelRatio(Math.min(devicePixelRatio, 2) * quality); renderer.setSize(w, h, false); camera.aspect = w / h; camera.fov = w / h < 0.9 ? 46 : 36; camera.setViewOffset(w, h, 0, h * 0.065, w, h);      // a bit higher, clear of the buttons below
  }
  // Changing the size wipes the picture, so it waits for the next one and is drawn over at once.
  let quality = 1, slow = 0, resize = false;

  // ---------- what the page tells it ----------

  const m4 = new THREE.Matrix4(), v0 = new THREE.Vector3(), ray = new THREE.Raycaster(), plane = new THREE.Plane();
  const ndc = (x, y) => { const b = canvas.getBoundingClientRect(); return new THREE.Vector2((x - b.left) / b.width * 2 - 1, 1 - (y - b.top) / b.height * 2); };
  function hits(a, b, [[x0, x1], [y0, y1], [z0, z1]]) {       // does the line from a to b go through the box?
    let t0 = 0, t1 = 1; const lo = [x0, y0, z0], hi = [x1, y1, z1];
    for (let i = 0; i < 3; i++) { const d = b[i] - a[i]; if (Math.abs(d) < 1e-9) { if (a[i] < lo[i] || a[i] > hi[i]) return false; continue; }
      const p = (lo[i] - a[i]) / d, q = (hi[i] - a[i]) / d; t0 = Math.max(t0, Math.min(p, q)); t1 = Math.min(t1, Math.max(p, q)); }
    return t0 < t1; }
  function inTheWay(station, p) { const body = fans.visible ? [...things, {name: 'the fan wall', box: [[-room.flaps - 0.32, -room.flaps], [-0.55, 0.55], [0.5, 1.32]]}] : things; return body.find(t => hits(station, p, t.box))?.name || null; }

  const api = {
    themes: Object.keys(LOOKS), things, stations, view, onView: null,
    theme(name) {
      look = LOOKS[name] || LOOKS.day; lookName = LOOKS[name] ? name : 'day'; const lines = lookName === 'blueprint';
      for (const s of solids) s.material = lines ? (s === ceiling ? unseen : flat) : s.userData.paint;
      for (const l of sketch) l.visible = lines; for (const p of patches) p.visible = lookName === 'day';
      hemi.intensity = look.hemi; hemi.color.set(lookName === 'night' ? '#5463ff' : '#fffaf3'); hemi.groundColor.set(lookName === 'night' ? '#1c1a5e' : '#e2cdb8');
      scene.environmentIntensity = look.env; sun.intensity = look.sun; top.intensity = look.top; fill.intensity = look.fill; renderer.toneMappingExposure = look.exposure;
      for (const l of lamps) l.intensity = look.lamp * 0.75; reading.intensity = look.lamp * 2.6; lit.intensity = look.lamp * 0.5; top.color.set(lookName === 'night' ? '#8b97ff' : '#fff3e2'); fill.color.set(lookName === 'night' ? '#6b78ff' : '#fff4e6');
      paints.carpet.color.set(look.glow ? '#9aa2ff' : '#ffffff'); paints.wall.color.set(look.glow ? '#a7adf0' : '#f4eee4'); paints.white.color.set(look.glow ? '#c9ccff' : '#fbf8f2'); paints.trim.color.set(look.glow ? '#b4b9f5' : '#fffdf9');
      paints.sky.emissiveIntensity = look.glow ? 0 : 1.0; paints.sky.color.set(look.glow ? '#161c58' : '#fff4de'); paints.bowl.emissiveIntensity = look.glow ? 1.3 : 0.12; paints.shade.emissiveIntensity = look.glow ? 1.2 : 0.1; screen.emissiveIntensity = look.glow ? 1.1 : 0.85;
      for (const m of [halo.material, limit.material, puckFill.material, puckRing.material, string.material, boxLines.material, tape]) m.color.set(look.accent);
      trail.material.color.set(look.trail); path.material.color.set(look.path);
    },
    fanWall(on) { fans.visible = on; },
    limits(b) { boxLines.visible = !!b; if (b) { boxLines.scale.set(b[0][1] - b[0][0], b[2][1] - b[2][0], b[1][1] - b[1][0]); boxLines.position.copy(at(b.map(([p, q]) => (p + q) / 2))); boxLines.computeLineDistances(); } },
    path(points) { path.count = Math.min(points?.length || 0, 420); for (let n = 0; n < path.count; n++) path.setMatrixAt(n, m4.makeTranslation(at(points[n]))); path.instanceMatrix.needsUpdate = true; },
    clearTrail() { past.length = 0; },
    size: () => { resize = true; },
    /* Where things are now. p: the drone, goal: where it's asked to be, lean: roll and pitch, spin: 0 to 1. */
    now({p, goal, roll = 0, pitch = 0, yaw = 0, spin = 0, flying = false, held = null, seconds = 0.016, trail: showTrail = true, steer = flying}) {
      here = p; drone.position.copy(at(p)); body.rotation.set(0, yaw, 0); body.rotateZ(-pitch); body.rotateX(roll);
      for (const {prop, blur, way} of props) { prop.rotation.y += way * spin * 55 * seconds; blur.material.opacity = spin * 0.34; }
      const up = p[2]; string.scale.y = Math.max(up, 0.001); string.position.copy(at([p[0], p[1], up / 2])); string.visible = up > 0.05;
      const g = goal || p; halo.position.copy(at([g[0], g[1], g[2] + 0.014 * scale])); halo.quaternion.copy(camera.quaternion); halo.scale.setScalar(held === 'drone' ? 1.16 : 1);
      limit.visible = flying; limit.position.copy(at(g)); puck.position.copy(at([g[0], g[1], 0.012])); puck.visible = steer; puckFill.material.opacity = held === 'floor' ? 0.34 : 0.14;
      if (flying && up > 0.04) { const last = past[past.length - 1]; if (!last || Math.hypot(...last.map((v, i) => v - p[i])) > 0.028) { past.push([...p]); if (past.length > 150) past.shift(); } }
      trail.count = showTrail ? past.length : 0; past.forEach((q, n) => { const s = 0.15 + 0.85 * (n / past.length); m4.makeScale(s, s, s).setPosition(at([q[0], q[1], q[2] + 0.014 * scale])); trail.setMatrixAt(n, m4); }); trail.instanceMatrix.needsUpdate = true;
      for (const s of stations) { s.blocked = inTheWay(s.at, p); s.line.visible = flying; if (!flying) continue;
        s.line.geometry.setFromPoints([at(s.at), at(p)]); s.line.computeLineDistances(); s.line.material.gapSize = s.blocked ? 0.07 : 0; s.line.material.color.set(s.blocked ? look.warn : look.accent); s.line.material.opacity = s.blocked ? 0.95 : 0.3; }
    },
    draw(time, seconds) {
      if (resize) { resize = false; size(); }
      if (pose.from) { const t = Math.min(1, (time - pose.start) / pose.ms), e = ease(t); camera.position.lerpVectors(pose.from, pose.eye, e); controls.target.lerpVectors(pose.look, pose.to, e); if (t === 1) pose.from = null; }
      else if (follow) { const [eye, to] = VIEWS[follow](here).map(at), k = 1 - Math.exp(-seconds * 4); camera.position.lerp(eye, k); controls.target.lerp(to, k); }
      controls.update();
      for (const w of walls) w.group.visible = v0.subVectors(camera.position, w.spot).dot(w.inward) > 0;
      above.visible = camera.position.y < H;
      renderer.render(scene, camera);
      // A slow computer gets fewer dots, not fewer pictures.
      if (seconds > 0.03 && seconds < 2) { if (++slow > 50 && quality > 0.55) { quality -= 0.15; slow = 0; resize = true; } } else slow = Math.max(0, slow - 1);
    },
    /* On the screen, in pixels, or null when it's behind you. */
    spot(p) { v0.copy(at(p)).project(camera); if (v0.z > 1) return null; const b = canvas.getBoundingClientRect(); return [(v0.x + 1) / 2 * b.width, (1 - v0.y) / 2 * b.height]; },
    /* What the pointer is on: the drone, the ring on the floor under it, or a piece of furniture. */
    what(x, y, p, goal, flying) {
      const b = canvas.getBoundingClientRect(), near = (q, r) => { const s = api.spot(q); return s && Math.hypot(s[0] - (x - b.left), s[1] - (y - b.top)) < r; };
      if (near([p[0], p[1], p[2] + 0.014 * scale], 46)) return {kind: 'drone'};
      ray.setFromCamera(ndc(x, y), camera);
      if (flying && ray.intersectObject(puckFill).length) return {kind: 'floor'};
      const hit = ray.intersectObjects(solids, false).find(h => h.object.visible && h.object.parent.visible); return hit?.object.userData.thing ? {kind: 'thing', name: hit.object.userData.thing} : null;
    },
    /* Where the hand is: on an upright sheet through `through` that faces you, or on the level floor. */
    hand(x, y, through, level) {
      const n = level ? new THREE.Vector3(0, 1, 0) : camera.getWorldDirection(new THREE.Vector3()).setY(0).normalize(); if (!n.lengthSq()) n.set(1, 0, 0);
      plane.setFromNormalAndCoplanarPoint(n, at(through)); ray.setFromCamera(ndc(x, y), camera); const q = ray.ray.intersectPlane(plane, new THREE.Vector3()); return q && q.distanceTo(camera.position) < 30 ? back(q) : null;
    },
    turning(on) { controls.enabled = on; },
    stop() { controls.dispose(); renderer.dispose(); }, camera, renderer, scene};
  /* Draw every kind of thing once, in every look. The first time a browser draws something new it can
     stop for a moment, and that must not happen in the air: a page that stands still lands the drone. */
  size(); view('house', true); camera.updateMatrixWorld();
  for (const name of ['night', 'blueprint', 'day']) {
    api.theme(name); above.visible = true; path.count = trail.count = 1; boxLines.visible = limit.visible = puck.visible = string.visible = true; for (const s of stations) s.line.visible = true;
    renderer.render(scene, camera);
  }
  path.count = trail.count = 0; boxLines.visible = limit.visible = puck.visible = string.visible = false; for (const s of stations) s.line.visible = false;
  return api;
}
