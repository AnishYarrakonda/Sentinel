/* The 3D room and the drone in it. It only draws: it never decides anything about the flight, and
   stopping never depends on it.

   The room's shapes and its light were worked out beforehand. They aren't in this repo, see README.md.
   Meters, in X 1's own numbers: x toward the printer, y toward the side door, z up. three.js has
   y up, so a spot (x, y, z) is drawn at (x, z, -y). at() is the only place that turns them. */

import * as THREE from './lib/three.js';
import {OrbitControls} from './lib/OrbitControls.js';
import {RoundedBoxGeometry} from './lib/RoundedBoxGeometry.js';
import {Reflector} from './lib/Reflector.js';
import {baked, shared, makePicture, makeDust, makeWash, makeRibbon} from './effects.js';

export const at = ([x, y, z]) => new THREE.Vector3(x, z, -y);
const back = v => [v.x, -v.z, v.y], clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const ease = t => t < 0.5 ? 8 * t ** 4 : 1 - (-2 * t + 2) ** 4 / 2;
const still = matchMedia('(prefers-reduced-motion: reduce)').matches;

/* day: sun through the blinds. night: lamps on. blueprint: lines only. day and night say how much of each light is on. */
const LOOKS = {
  day: {accent: '#2f55ff', trail: ['#5d8bff', '#ff9d6b'], path: '#1d2f9e', warn: '#d9480f', day: [0.97, 0.985, 1.1], night: [0, 0, 0], lines: 0, exposure: 1.75, beam: 0.1, lamp: 0, high: '#dfe6f0', low: '#a9b4c6', dust: 1, glow: 0.3, drone: 1.5},
  night: {accent: '#ffb27f', trail: ['#ffc79c', '#5a6bff'], path: '#ffd9bd', warn: '#ff7a45', day: [0.02, 0.034, 0.09], night: [1, 1, 1], lines: 0, exposure: 1.05, beam: 0, lamp: 0.006, high: '#0c1030', low: '#05060f', dust: 0.05, glow: 0.6, drone: 1.3},
  blueprint: {accent: '#ffffff', trail: ['#ffffff', '#ffc6a0'], path: '#ffffff', warn: '#ffc6a0', day: [0.2, 0.2, 0.2], night: [0, 0, 0], lines: 1, exposure: 1.2, beam: 0, lamp: 0, high: '#2340c8', low: '#14239a', dust: 0, glow: 0.2, drone: 1.2}};

/* Fetches the room before anything is drawn, so nothing has to load while a drone is in the air. */
export async function loadRoom() {
  const here = new URL('./room/', import.meta.url).href, {default: room} = await import('./room/room.js'); if (!room) return null;
  const picture = async (name, color) => { const i = new Image(); i.src = here + name + '.webp'; await i.decode(); const t = new THREE.Texture(i); t.colorSpace = color ? THREE.SRGBColorSpace : THREE.NoColorSpace; t.needsUpdate = true; return t; };
  const patterns = [...new Set(Object.values(room.materials).map(m => m.pattern).filter(Boolean))], maps = ['shell-day', 'shell-night', 'things-day', 'things-night'];
  const got = await Promise.all([...patterns.map(p => picture(p, true)), ...maps.map(m => picture(m, false))]), pictures = {};
  [...patterns, ...maps].forEach((n, i) => pictures[n] = got[i]);
  for (const p of patterns) { pictures[p].wrapS = pictures[p].wrapT = THREE.RepeatWrapping; pictures[p].anisotropy = 12; }
  for (const m of maps) pictures[m].channel = 1;
  return {room, pictures};
}

export function makeStage(canvas, room, {scale = 2, assets} = {}) {
  const {room: built, pictures} = assets;
  const renderer = new THREE.WebGLRenderer({canvas, antialias: true, powerPreference: 'high-performance'});
  renderer.toneMapping = THREE.NoToneMapping; renderer.autoClear = false; renderer.info.autoReset = true;
  const scene = new THREE.Scene(), over = new THREE.Scene(), camera = new THREE.PerspectiveCamera(50, 1, 0.04, 60);      // over: the rings and lines, drawn on top of the finished picture
  const H = room.ceiling, B = room.blank_x, D = room.desk_y, S = room.side_y, f = v => v / 100 - room.flaps;             // f: "cm from the flaps" into X 1's numbers

  // ---------- the room ----------

  const bytes = (text, Kind) => { const b = atob(text), a = new Uint8Array(b.length); for (let n = 0; n < b.length; n++) a[n] = b.charCodeAt(n); return new Kind(a.buffer); };
  const WALLS = {blank: [[B, D], [1, 0]], desk: [[B, D], [0, 1]], far: [[room.far_x, D], [-1, 0]], side: [[B, S], [0, -1]], step: [[room.corner_x, S], [1, 0]], wide: [[room.corner_x, room.wide_y], [0, -1]]};
  const groups = {}, group = name => groups[name] ||= (() => { const g = new THREE.Group(); scene.add(g); return g; })(), paints = {};
  const screens = ['screen1', 'screen2'].map(() => { const c = document.createElement('canvas'); [c.width, c.height] = [640, 360]; const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 8; return {c: c.getContext('2d'), t}; });
  const paintFor = (name, atlas) => paints[atlas + name] ||= (() => {
    const m = built.materials[name], metal = m.metal || 0, screen = /^screen/.test(name) ? screens[name.at(-1) - 1].t : null;
    return baked({color: m.color || '#ffffff', map: m.pattern ? pictures[m.pattern] : null, lightMap: pictures[atlas + '-day'], roughness: m.rough, metalness: metal, envMapIntensity: metal ? 1.6 : name === 'carpet' || m.rough > 0.9 ? 0 : 0.9,
      side: name === 'slat' ? THREE.DoubleSide : THREE.FrontSide, ...screen && {emissive: '#ffffff', emissiveMap: screen, emissiveIntensity: 1.1}},
      {night: pictures[atlas + '-night'], dayMost: built.brightest[atlas + '-day'], nightMost: built.brightest[atlas + '-night'], glowDay: m.day, glowNight: m.night, carpet: name === 'carpet'});
  })();
  const set = (g, name, array, size, scaled) => g.setAttribute(name, new THREE.BufferAttribute(array, size, scaled));
  for (const p of built.parts) {
    const g = new THREE.BufferGeometry(), spots = bytes(p.spots, Uint16Array), real = new Float32Array(spots.length), uv = bytes(p.pattern, Uint16Array), size = built.materials[p.material].size || 1, flat = new Float32Array(uv.length);
    for (let n = 0; n < spots.length; n++) real[n] = spots[n] / 65535 * p.span + p.low[n % 3];
    for (let n = 0; n < uv.length; n++) flat[n] = uv[n] / 65535 * p.far;
    set(g, 'position', real, 3); set(g, 'normal', bytes(p.normals, Int8Array), 3, true); set(g, 'uv', flat, 2); set(g, 'uv1', bytes(p.light, Uint16Array), 2, true);
    g.setIndex(new THREE.BufferAttribute(bytes(p.index, p.wide ? Uint32Array : Uint16Array), 1)); group(p.group).add(new THREE.Mesh(g, paintFor(p.material, p.atlas)));
  }
  /* Each wall is a group that leaves when the camera stands behind it, so you always look in. */
  const walls = Object.entries(WALLS).map(([name, [spot, inward]]) => ({group: group(name), spot: at([...spot, 0]), inward: at([...inward, 0])}));
  // The closet doors are real mirrors here. In the room they're covered with a sheet when something flies.
  const [mx, m0, m1, mz0, mz1] = built.mirror, mirror = new Reflector(new THREE.PlaneGeometry(m1 - m0, mz1 - mz0), {textureWidth: 1024, textureHeight: 1024, color: '#c9ced0', multisample: 4});
  mirror.rotation.y = Math.PI / 2; mirror.position.copy(at([mx, (m0 + m1) / 2, (mz0 + mz1) / 2])); group('blank').add(mirror);
  const tape = new THREE.MeshBasicMaterial({color: '#1a3de0'});
  for (const [x, y] of room.marks) for (const t of [0.785, -0.785]) { const m = new THREE.Mesh(new THREE.PlaneGeometry(0.24, 0.03), tape); m.rotation.set(-Math.PI / 2, 0, t); m.position.copy(at([x, y, 0.004])); scene.add(m); }

  // ---------- what can be in the way. Every size here is a guess from photos ----------

  const NAMES = {bookshelf: 'the TV unit'}, things = [];
  for (const [name, [x, y, h]] of Object.entries(room.furniture || {})) things.push({name: NAMES[name] || 'the ' + name, box: [x.map(v => v - room.flaps), y, [name === 'monitors' ? 0.7 : 0, h]]});
  const [g1, g2] = built.globes;
  things.push({name: 'the desk chair', box: [[2.15, 2.7], [-1.28, -0.7], [0, 1.02]]}, ...[g1, g2].map(([x, y, z]) => ({name: 'the floor lamp', box: [[x - 0.11, x + 0.11], [y - 0.11, y + 0.11], [z - 0.11, z + 0.11]]})), {name: 'the printer', box: [[f(662), f(702)], [-0.16, 0.28], [0.82, 1.03]]},
    {name: 'the low table', box: [[f(545), f(630)], [-1.32, -0.76], [0, 0.45]]}, {name: 'the cardboard box', box: [[1.35, 1.75], [1.65, 1.95], [0, 0.3]]});

  // ---------- light ----------

  const sun = at(built.sun), beam = {sun, gap: built.gap, top: built.door[2], at: -D};
  const shot = makePicture(renderer, beam, built.globes.map(at)), dust = makeDust(beam), puff = makeWash(); scene.add(dust, puff);
  const cube = new THREE.WebGLCubeRenderTarget(128, {type: THREE.HalfFloatType}), six = new THREE.CubeCamera(0.05, 20, cube), pmrem = new THREE.PMREMGenerator(renderer), shines = {}; six.position.copy(at([0.9, 0, 1.0]));
  const lit = new THREE.PointLight('#8ea2ff', 0, 1.9, 2); scene.add(lit);

  // ---------- the drone: a Crazyflie 2.1+ with the Flow deck under it and the Lighthouse deck on top ----------

  const drone = new THREE.Group(), body = new THREE.Group(), props = [], leds = []; scene.add(drone); drone.add(body); body.scale.setScalar(scale);
  const own = [], skin = (color, more = {}) => { const m = new THREE.MeshStandardMaterial({color, roughness: 0.5, ...more}); own.push(m); return m; };
  {
    const pcb = skin('#101114', {roughness: 0.38}), gold = skin('#d9a94a', {metalness: 1, roughness: 0.3}), silver = skin('#c9ccd2', {metalness: 1, roughness: 0.32}), ivory = skin('#e8e6e0', {roughness: 0.45}), chip = skin('#1b1c20', {roughness: 0.25}), foil = skin('#aeb4bf', {metalness: 0.75, roughness: 0.42}), label = skin('#2b4fd8', {roughness: 0.4}), red = skin('#c22f25'), black = skin('#0c0c0e');
    const put = (geometry, m, x, y, z, parent = body) => { const p = new THREE.Mesh(geometry, m); p.position.set(x, y, z); parent.add(p); return p; };
    const slab = (w, h, d, x, y, z, m, r = 0.0006, parent) => put(new RoundedBoxGeometry(w, h, d, 2, Math.min(r, h / 2.1, w / 2.1, d / 2.1)), m, x, y, z, parent);
    const can = (r0, r1, h, x, y, z, m, n = 24, parent) => put(new THREE.CylinderGeometry(r0, r1, h, n), m, x, y, z, parent);
    slab(0.031, 0.0016, 0.031, 0, 0.0115, 0, pcb); slab(0.021, 0.0012, 0.028, 0, 0.0062, 0, pcb); can(0.0016, 0.0016, 0.0012, 0.004, 0.0051, 0.003, chip); slab(0.005, 0.0014, 0.004, -0.004, 0.0051, -0.004, chip);      // main board, Flow deck with its camera
    for (const [x, z, w, d] of [[0.004, 0.0085, 0.006, 0.006], [-0.008, -0.009, 0.005, 0.005], [0.01, -0.009, 0.004, 0.0035], [-0.0095, 0.009, 0.003, 0.004]]) slab(w, 0.0011, d, x, 0.0129, z, chip);
    for (const s of [-1, 1]) for (let n = 0; n < 10; n++) { slab(0.0011, 0.017, 0.0011, -0.009 + n * 0.002, 0.0165, s * 0.0112, gold, 0.0002); } for (const s of [-1, 1]) for (const y of [0.0132, 0.0243]) slab(0.0212, 0.0024, 0.0024, 0, y, s * 0.0112, black);
    slab(0.0295, 0.0068, 0.0178, 0, 0.0177, 0, foil, 0.0022); slab(0.017, 0.0004, 0.0179, 0.001, 0.0211, 0, label, 0.0002); slab(0.004, 0.0062, 0.0168, -0.0148, 0.0177, 0, skin('#e3c04a', {roughness: 0.6}), 0.001);      // battery
    for (const [m, z] of [[red, 0.0022], [black, -0.0022]]) put(new THREE.TubeGeometry(new THREE.CatmullRomCurve3([[-0.016, 0.0178, z], [-0.022, 0.0172, z * 1.3], [-0.023, 0.0135, z], [-0.018, 0.0127, z]].map(q => new THREE.Vector3(...q))), 20, 0.00072, 8), m, 0, 0, 0); slab(0.0055, 0.0032, 0.007, -0.0148, 0.0137, 0, ivory);
    slab(0.0285, 0.0014, 0.0285, 0, 0.0262, 0, pcb); slab(0.006, 0.001, 0.006, 0, 0.0274, 0, chip);                    // Lighthouse deck and its four eyes
    for (const sx of [1, -1]) for (const sz of [1, -1]) { slab(0.0052, 0.0022, 0.0038, sx * 0.0098, 0.0279, sz * 0.0102, chip); slab(0.0028, 0.0004, 0.0028, sx * 0.0098, 0.0291, sz * 0.0102, skin('#26204a', {roughness: 0.05, metalness: 0.4}), 0.0001); for (const k of [-1, 1]) slab(0.0006, 0.0012, 0.003, sx * 0.0098 + k * 0.0032, 0.0275, sz * 0.0102, gold, 0.0001); }
    slab(0.0058, 0.0009, 0.011, 0.0152, 0.0127, 0, ivory, 0.0002); can(0.0006, 0.0006, 0.016, 0.0165, 0.0206, 0.0125, silver, 10);      // the antenna is at the front
    const streaks = (() => { const c = document.createElement('canvas'); c.width = c.height = 256; const g = c.getContext('2d'), k = g.createConicGradient(0, 128, 128); for (const [p, a] of [[0, 0.85], [0.1, 0.35], [0.28, 0.12], [0.46, 0.3], [0.5, 0.85], [0.6, 0.35], [0.78, 0.12], [0.96, 0.3], [1, 0.85]]) k.addColorStop(p, `rgba(255,255,255,${a})`); g.fillStyle = k; g.beginPath(); g.arc(128, 128, 127, 0, 7); g.fill(); g.globalCompositeOperation = 'destination-out'; const r = g.createRadialGradient(128, 128, 0, 128, 128, 128); r.addColorStop(0, 'rgba(0,0,0,.8)'); r.addColorStop(0.25, 'rgba(0,0,0,.35)'); r.addColorStop(0.9, 'rgba(0,0,0,0)'); r.addColorStop(1, 'rgba(0,0,0,.9)'); g.fillStyle = r; g.fillRect(0, 0, 256, 256); return new THREE.CanvasTexture(c); })();
    const blade = (() => { const s = new THREE.Shape(); s.moveTo(0.001, -0.0012); s.bezierCurveTo(0.006, -0.0042, 0.014, -0.0045, 0.0222, -0.0017); s.quadraticCurveTo(0.0236, 0, 0.0222, 0.0014); s.bezierCurveTo(0.014, 0.0026, 0.006, 0.0026, 0.001, 0.0012);
      const g = new THREE.ExtrudeGeometry(s, {depth: 0.0005, bevelEnabled: false, curveSegments: 10}); g.rotateX(-Math.PI / 2); const p = g.attributes.position; for (let n = 0; n < p.count; n++) { const r = p.getX(n) / 0.0235; p.setY(n, p.getY(n) - p.getZ(n) * (0.62 - 0.4 * r)); } g.computeVertexNormals(); return g; })();
    for (let n = 0; n < 4; n++) { const t = Math.PI / 4 + n * Math.PI / 2, x = 0.046 * Math.cos(t), z = 0.046 * Math.sin(t), front = x > 0;
      const arm = slab(0.03, 0.0016, 0.0062, x * 0.64, 0.0115, z * 0.64, pcb, 0.0005); arm.rotation.y = -t; for (const s of [-1, 1]) { const line = slab(0.026, 0.0003, 0.0005, x * 0.62, 0.0124, z * 0.62, gold, 0.0001); line.rotation.y = -t; line.translateZ(s * 0.0018); }
      can(0.0046, 0.0046, 0.0125, x, 0.0135, z, ivory, 28); can(0.0036, 0.0036, 0.0185, x, 0.0145, z, silver, 28); can(0.0033, 0.0016, 0.0035, x, 0.0042, z, ivory); can(0.0011, 0.0024, 0.0042, x * 1.05, 0.0016, z * 1.05, ivory, 14); can(0.0005, 0.0005, 0.004, x, 0.0255, z, silver, 10);
      const prop = new THREE.Group(); prop.position.set(x, 0.0262, z); body.add(prop); const fan = skin(front ? '#1b2352' : '#141418', {roughness: 0.3, transparent: true}); can(0.0024, 0.0024, 0.0028, 0, 0, 0, fan, 20, prop);
      for (const turn of [0, Math.PI]) { const b = put(blade, fan, 0, 0, 0, prop); b.rotation.y = turn; }
      const blur = new THREE.Mesh(new THREE.CircleGeometry(0.0236, 48), new THREE.MeshBasicMaterial({color: front ? '#2c4bd6' : '#23242c', map: streaks, transparent: true, opacity: 0, side: THREE.DoubleSide, depthWrite: false})); blur.rotation.x = -Math.PI / 2; blur.position.set(x, 0.0268, z); body.add(blur);
      props.push({prop, blur, fan, way: n % 2 ? 1 : -1, turn: n * 1.3}); const led = put(new THREE.SphereGeometry(0.0011, 10, 8), new THREE.MeshBasicMaterial({color: '#000000'}), x * 0.27, 0.0131, z * 0.27); leds.push({led, color: new THREE.Color(front ? '#2dff8a' : '#3d6bff')}); } }
  // Its soft shadow: four propellers and a body, blurrier the higher it is.
  const shade = new THREE.Mesh(new THREE.PlaneGeometry(1.8, 1.8), new THREE.ShaderMaterial({transparent: true, depthWrite: false, uniforms: {high: {value: 0}, yaw: {value: 0}, k: {value: 1}}, vertexShader: 'varying vec2 p; void main() { p = position.xy; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
    fragmentShader: `varying vec2 p; uniform float high, yaw, k; void main() { float s = 0.016 + 0.17 * high, c = cos(yaw), n = sin(yaw); vec2 q = vec2(c * p.x + n * p.y, -n * p.x + c * p.y) / ${scale.toFixed(1)}; s /= ${scale.toFixed(1)}; float a = 0.0, w = 0.00042 / (0.00042 + s * s);
      a += 1.25 * w * exp(-dot(q, q) / (2.0 * (0.00016 + s * s))); for (int i = 0; i < 4; i++) { vec2 m = vec2(i < 2 ? 0.0325 : -0.0325, i == 0 || i == 3 ? 0.0325 : -0.0325); a += 0.7 * w * exp(-dot(q - m, q - m) / (2.0 * (0.0002 + s * s))); } gl_FragColor = vec4(0.0, 0.0, 0.0, min(a, 0.82) * k * smoothstep(0.9, 0.6, length(p))); }`}));
  shade.rotation.x = -Math.PI / 2; scene.add(shade);

  // ---------- around the drone: where it's asked to be, the 0.30 m it may be off, its line to the floor, its trail ----------

  const clear = (color, opacity) => new THREE.MeshBasicMaterial({color, transparent: true, opacity, side: THREE.DoubleSide, depthWrite: false, depthTest: false});
  const halo = new THREE.Group(), haloRing = new THREE.Mesh(new THREE.RingGeometry(0.139, 0.1435, 96), clear('#2f55ff', 0.95)), haloArcs = new THREE.Group(), limit = new THREE.Mesh(new THREE.RingGeometry(0.2975, 0.3, 128), clear('#2f55ff', 0.4));
  for (let n = 0; n < 3; n++) haloArcs.add(new THREE.Mesh(new THREE.RingGeometry(0.155, 0.1575, 40, 1, n * 2.0944, 1.1), haloRing.material)); halo.add(haloRing, haloArcs);
  const puck = new THREE.Group(), puckFill = new THREE.Mesh(new THREE.CircleGeometry(0.13, 64), clear('#2f55ff', 0.14)), puckRing = new THREE.Mesh(new THREE.RingGeometry(0.1335, 0.14, 96), clear('#2f55ff', 0.9)), pulse = new THREE.Mesh(new THREE.RingGeometry(0.137, 0.14, 96), clear('#2f55ff', 0.5));
  puck.add(puckFill, puckRing, pulse); puck.rotation.x = -Math.PI / 2; limit.rotation.x = -Math.PI / 2;
  const arrows = new THREE.Group(); for (let n = 0; n < 4; n++) { const a = new THREE.Mesh(new THREE.CircleGeometry(0.018, 3), puckRing.material); a.position.set(Math.cos(n * Math.PI / 2) * 0.178, Math.sin(n * Math.PI / 2) * 0.178, 0); a.rotation.z = n * Math.PI / 2; arrows.add(a); } puck.add(arrows);
  const string = new THREE.Mesh(new THREE.CylinderGeometry(0.0016, 0.0016, 1, 6), clear('#2f55ff', 0.5)); over.add(halo, limit, puck, string);
  const ribbon = makeRibbon(), past = []; scene.add(ribbon);
  const path = new THREE.Points(new THREE.BufferGeometry(), new THREE.ShaderMaterial({transparent: true, depthWrite: false, uniforms: {color: {value: new THREE.Color()}, time: shared.time, high: {value: 800}, count: {value: 1}},
    vertexShader: 'attribute float n; uniform float time, high, count; varying float k; void main() { float t = fract(n / count - time * 0.22); k = pow(1.0 - t, 10.0); vec4 q = modelViewMatrix * vec4(position, 1.0); gl_Position = projectionMatrix * q; gl_PointSize = clamp(high * (0.011 + 0.02 * k) / -q.z, 2.0, 40.0); }',
    fragmentShader: 'uniform vec3 color; varying float k; void main() { float r = length(gl_PointCoord - 0.5) * 2.0; gl_FragColor = vec4(color * (1.0 + 2.5 * k), smoothstep(1.0, 0.7, r) * (0.62 + 0.38 * k)); }'})); path.frustumCulled = false; path.visible = false; scene.add(path);
  const boxLines = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(1, 1, 1)), new THREE.LineDashedMaterial({color: '#2f55ff', dashSize: 0.05, gapSize: 0.035, transparent: true, opacity: 0.8})); boxLines.visible = false; over.add(boxLines);
  const stations = room.stations.map((s, n) => { const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(), new THREE.Vector3()]), new THREE.LineDashedMaterial({transparent: true, opacity: 0.5, dashSize: 0.06, gapSize: 0})); line.frustumCulled = false; line.visible = false; over.add(line);
    const aim = at(s.aim).normalize(), side = new THREE.Vector3().crossVectors(aim, new THREE.Vector3(0, 1, 0)).normalize(); shared.sweepAt.value[n].copy(at(s.at)); shared.sweepAim.value[n].copy(aim); return {...s, line, blocked: null, aim3: aim, side3: side}; });

  // The fan wall is not in the room now. This is where it is planned to go.
  const fans = new THREE.Group(); fans.visible = false; scene.add(fans);
  { const pine = skin('#c59a66', {roughness: 0.7}), dark = skin('#141417', {roughness: 0.45}), x = -room.flaps, z0 = 0.6, plank = ([a, b], [c, d], [e, g]) => { const m = new THREE.Mesh(new RoundedBoxGeometry(b - a, g - e, d - c, 2, 0.003), pine); m.position.copy(at([(a + b) / 2, (c + d) / 2, (e + g) / 2])); fans.add(m); };
    plank([x - 0.45, x + 0.16], [-0.61, 0.61], [0, 0.018]); for (const y of [-0.53, 0.5]) { plank([x - 0.3, x], [y, y + 0.02], [0.1, 1.32]); plank([x - 0.32, x - 0.27], [y, y + 0.04], [0, 1.32]); } for (const z of [z0 - 0.05, z0 + 0.7]) plank([x - 0.32, x - 0.28], [-0.53, 0.53], [z, z + 0.05]);
    const ring = new THREE.InstancedMesh(new THREE.TorusGeometry(0.063, 0.006, 10, 36), dark, 35), blade = new THREE.InstancedMesh(new THREE.BoxGeometry(0.003, 0.054, 0.03), dark, 245), hub = new THREE.InstancedMesh(new THREE.CylinderGeometry(0.021, 0.021, 0.016, 24), dark, 35), o = new THREE.Object3D(); let b = 0;
    for (let n = 0; n < 35; n++) { const p = at([x - 0.28, -0.49 + (n % 7 + 0.5) * 0.14, z0 + (Math.floor(n / 7) + 0.5) * 0.14]); o.position.copy(p); o.rotation.set(0, Math.PI / 2, 0); o.updateMatrix(); ring.setMatrixAt(n, o.matrix); o.rotation.set(0, 0, Math.PI / 2); o.updateMatrix(); hub.setMatrixAt(n, o.matrix); for (let k = 0; k < 7; k++) { o.position.copy(p); o.rotation.set(k * Math.PI / 3.5 + n, 0.6, 0); o.translateY(0.034); o.updateMatrix(); blade.setMatrixAt(b++, o.matrix); } } fans.add(ring, blade, hub); }

  // ---------- camera ----------

  const controls = new OrbitControls(camera, canvas);
  Object.assign(controls, {enableDamping: true, dampingFactor: 0.06, minDistance: 0.35, maxDistance: 13, maxPolarAngle: Math.PI * 0.495, zoomSpeed: 0.7, rotateSpeed: 0.55, panSpeed: 0.6});
  const pose = {from: null}; let follow = null, here = [0, 0, 0], viewName = 'room', wide = 50, wideNow = 50, kick = 0;
  const narrow = () => camera.aspect < 0.9;
  const VIEWS = {
    room: () => narrow() ? [[-1.5, -0.75, 1.72], [0.9, 0.1, 0.1], 72] : [[-1.5, -0.98, 1.0], [1.5, 0.36, 0.2], 60],
    house: () => narrow() ? [[-6.5, -7, 8.5], [2.2, 0.5, 0], 46] : [[-3.4, -6.3, 5.9], [2.2, 0.4, 0.2], 36],
    behind: p => [[p[0] - 0.95, p[1] - 0.1, p[2] + 0.34], [p[0] + 0.9, p[1] + 0.04, p[2] + 0.0], 52],
    above: () => narrow() ? [[0.5, -0.01, 8], [0.52, 0, 0], 46] : [[0.95, 0.0, 5.3], [0.97, 0, 0], 36],
    side: p => [[p[0], -1.3, Math.max(p[2], 0.1) + 0.22], [p[0], 0, Math.max(p[2] - 0.06, 0.0)], 48]};
  function view(name, quick = false, seconds = 1.25) {
    viewName = name; follow = name === 'behind' || name === 'side' ? name : null;
    const [eye, to, w] = VIEWS[name](here); wide = w;
    if (quick || still) { camera.position.copy(at(eye)); controls.target.copy(at(to)); wideNow = w; controls.update(); pose.from = null; return; }
    Object.assign(pose, {from: camera.position.clone(), look: controls.target.clone(), eye: at(eye), to: at(to), start: performance.now(), ms: seconds * 1000, lift: Math.min(0.35, camera.position.distanceTo(at(eye)) * 0.08)});
  }
  controls.addEventListener('start', () => { pose.from = null; follow = null; if (viewName !== 'room') { viewName = 'free'; } api.onView?.(viewName); });

  function size() {
    const w = canvas.clientWidth || 1, h = canvas.clientHeight || 1, dots = Math.min(devicePixelRatio, 2) * quality;
    renderer.setPixelRatio(dots); renderer.setSize(w, h, false); camera.aspect = w / h; camera.setViewOffset(w, h, 0, h * 0.05, w, h);      // a bit higher, clear of the buttons below
    shot.size(Math.round(w * dots), Math.round(h * dots)); for (const m of [dust, puff, path]) m.material.uniforms.high.value = h * dots;
  }
  // Changing the size wipes the picture, so it waits for the next one and is drawn over at once.
  let quality = 1, slow = 0, resize = false;

  // ---------- what the page tells it ----------

  const v0 = new THREE.Vector3(), ray = new THREE.Raycaster(), plane = new THREE.Plane(), tint = new THREE.Color();
  const ndc = (x, y) => { const b = canvas.getBoundingClientRect(); return new THREE.Vector2((x - b.left) / b.width * 2 - 1, 1 - (y - b.top) / b.height * 2); };
  function hits(a, b, [[x0, x1], [y0, y1], [z0, z1]]) {       // how far along the line from a to b the box starts, or null when it misses
    let t0 = 0, t1 = 1; const lo = [x0, y0, z0], hi = [x1, y1, z1];
    for (let i = 0; i < 3; i++) { const d = b[i] - a[i]; if (Math.abs(d) < 1e-9) { if (a[i] < lo[i] || a[i] > hi[i]) return null; continue; }
      const p = (lo[i] - a[i]) / d, q = (hi[i] - a[i]) / d; t0 = Math.max(t0, Math.min(p, q)); t1 = Math.min(t1, Math.max(p, q)); }
    return t0 < t1 ? t0 : null; }
  function inTheWay(station, p) { const all = fans.visible ? [...things, {name: 'the fan wall', box: [[-room.flaps - 0.32, -room.flaps], [-0.55, 0.55], [0.5, 1.32]]}] : things; return all.find(t => hits(station, p, t.box) !== null)?.name || null; }

  let look = LOOKS.day, lookName = '', wave = null, ping = null, wash = 0, lastUp = 0, lastP = [0, 0, 0], speed = 0, heights = [], drewScreens = -1e9, seen = 0, dusty = 0;
  const now = {exposure: 1, beam: 0, lamp: 0, dust: 0, plain: 0, glow: 0.3, drone: 1, high: new THREE.Color(), low: new THREE.Color()};      // glides to what the theme wants
  const settle = k => { for (const n of ['exposure', 'beam', 'lamp', 'dust', 'glow', 'drone']) now[n] += (look[n] - now[n]) * k; now.plain += (look.lines - now.plain) * k; now.high.lerp(tint.set(look.high), k); now.low.lerp(tint.set(look.low), k); };

  function wear() {                                     // the colors of the rings and lines
    for (const m of [haloRing.material, limit.material, puckFill.material, puckRing.material, pulse.material, string.material, boxLines.material]) m.color.set(look.accent);
    shared.edge.value.set(lookName === 'day' ? '#3f63ff' : lookName === 'night' ? '#ff9a5c' : '#cfdcff'); ribbon.material.uniforms.head.value.set(look.trail[0]); ribbon.material.uniforms.tail.value.set(look.trail[1]); path.material.uniforms.color.value.set(look.path); tape.color.set(lookName === 'night' ? '#0d1338' : lookName === 'day' ? '#1a3de0' : '#ffffff');
    const shine = shines[lookName]; if (shine) { scene.environment = shine; } lit.color.copy(shared.edge.value); }

  const api = {
    themes: Object.keys(LOOKS), things, stations, view, onView: null,
    /* The new theme spreads from the drone through the room, unless quick. */
    theme(name, quick = still) {
      const before = look; look = LOOKS[name] || LOOKS.day; const was = lookName; lookName = LOOKS[name] ? name : 'day'; if (was === lookName && !quick) return;
      const s = shared; s.dayFrom.value.set(...before.day); s.nightFrom.value.set(...before.night); s.dayTo.value.set(...look.day); s.nightTo.value.set(...look.night); s.lines.value.set(before.lines, look.lines); wear();
      if (quick || !was) { s.wave.value.w = 99; s.edgeOn.value = 0; wave = null; settle(1); return; }
      s.wave.value.set(here[0], here[2], -here[1], 0); wave = {start: performance.now(), ms: 1700, far: 9.5}; },
    /* The first thing you see: a drawing of the room that turns into the room. */
    intro(seconds = 3.4) { if (still) return view('room', true); const to = lookName; look = LOOKS.blueprint; lookName = 'blueprint'; api.theme('blueprint', true); camera.position.copy(at([4.6, 1.15, 2.05])); controls.target.copy(at([1.2, 0.1, 0.5])); wideNow = 62; view('room', false, seconds); if (to !== 'blueprint') { api.theme(to); wave.start += 650; wave.ms = 2300; } },
    fanWall(on) { fans.visible = on; },
    limits(b) { boxLines.visible = !!b; if (b) { boxLines.scale.set(b[0][1] - b[0][0], b[2][1] - b[2][0], b[1][1] - b[1][0]); boxLines.position.copy(at(b.map(([p, q]) => (p + q) / 2))); boxLines.computeLineDistances(); } },
    path(points) { path.visible = !!points?.length; if (!path.visible) return; const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(points.flatMap(q => at(q).toArray()), 3)); g.setAttribute('n', new THREE.Float32BufferAttribute(points.map((_, n) => n), 1)); path.geometry.dispose(); path.geometry = g; path.material.uniforms.count.value = points.length; },
    clearTrail() { past.length = 0; },
    size: () => { resize = true; },
    /* Where things are now. p: the drone, goal: where it's asked to be, roll and pitch: how it leans, spin: 0 to 1. */
    now({p, goal, roll = 0, pitch = 0, yaw = 0, spin = 0, flying = false, held = null, seconds = 0.016, trail: showTrail = true, steer = flying, lines = true}) {
      here = p; drone.position.copy(at(p)); body.rotation.set(0, yaw, 0); body.rotateZ(-pitch); body.rotateX(roll); const up = p[2], t = shared.time.value;
      if (seconds > 0.001) { const s = Math.hypot(...p.map((v, i) => v - lastP[i])) / seconds; speed += (Math.min(s, 4) - speed) * Math.min(1, seconds * 6); lastP = [...p]; }
      for (const q of props) { q.turn += q.way * spin * 47 * seconds; q.prop.rotation.y = q.turn; q.blur.rotation.z = q.turn * 0.37; q.blur.material.opacity = spin * 0.62; q.fan.opacity = 1 - spin * 0.78; }
      if (spin > 0.3) body.position.set(Math.sin(t * 71) * 0.0004, Math.sin(t * 93) * 0.0004, 0); else body.position.set(0, 0, 0);
      shared.drone.value.copy(drone.position); const near = spin * Math.exp(-up * 2.6), started = spin > 0.15 && up < 0.12 && !lastUp; if (started && !still) { ping = {start: performance.now(), p: drone.position.clone()}; kick = 1; } if (spin < 0.05) lastUp = 0; else if (spin > 0.15) lastUp = 1;
      wash += ((up < 0.25 ? 1.35 : 1) * near - wash) * Math.min(1, seconds * 5); shared.wash.value = wash;
      shade.position.set(p[0], 0.0055, -p[1]); const u = shade.material.uniforms; u.high.value = up; u.yaw.value = yaw; u.k.value = lookName === 'night' ? 0.7 : lookName === 'day' ? 1 : 0;
      for (const [n, {led, color}] of leds.entries()) led.material.color.copy(color).multiplyScalar(spin > 0.1 ? 9 : 2.5 + 3 * (Math.sin(t * 2.4 + n) > 0.6)); lit.position.copy(drone.position).add(v0.set(0, 0.06, 0)); lit.intensity = now.glow * (0.25 + 0.75 * spin) * (held === 'drone' ? 1.7 : 1) * 0.35;
      string.scale.y = Math.max(up, 0.001); string.position.copy(at([p[0], p[1], up / 2])); string.visible = up > 0.05;
      const g = goal || p, grow = held === 'drone' ? 1.16 : 1; halo.position.copy(at([g[0], g[1], g[2] + 0.014 * scale])); halo.quaternion.copy(camera.quaternion); halo.scale.setScalar(halo.scale.x + (grow - halo.scale.x) * Math.min(1, seconds * 14)); haloArcs.rotation.z = t * (held === 'drone' ? 1.9 : 0.5);
      limit.visible = flying; limit.position.copy(at(g)); puck.position.copy(at([g[0], g[1], 0.012])); puck.visible = steer; puckFill.material.opacity = held === 'floor' ? 0.34 : 0.12; const beat = t * 0.7 % 1; pulse.scale.setScalar(1 + beat * 1.3); pulse.material.opacity = 0.45 * (1 - beat) ** 2;
      if (flying && up > 0.04) { const q = at([p[0], p[1], up + 0.014 * scale]), last = past[past.length - 1]; if (!last || last.distanceTo(q) > 0.012) { past.push(q); if (past.length > 220) past.shift(); } } else if (past.length && !flying) past.splice(0, 3);
      ribbon.visible = showTrail && past.length > 2; if (ribbon.visible) ribbon.follow(past, camera);
      let off = 0; for (const [n, s] of stations.entries()) { s.blocked = inTheWay(s.at, p); s.line.visible = flying && lines; const a = (t * 0.42 + n * 0.5) % 1 * 2.2 - 1.1; shared.sweepWay.value[n].copy(s.side3).multiplyScalar(Math.cos(a)).addScaledVector(s.aim3, -Math.sin(a)); if (!s.line.visible) continue; off = 1;
        s.line.geometry.setFromPoints([at(s.at), at(p)]); s.line.computeLineDistances(); s.line.material.gapSize = s.blocked ? 0.07 : 0; s.line.material.color.set(s.blocked ? look.warn : look.accent); const hit = Math.abs(shared.sweepWay.value[n].dot(v0.subVectors(at(p), at(s.at)).normalize())) < 0.03; s.line.material.opacity = s.blocked ? 0.95 : hit ? 0.9 : 0.22; }
      shared.sweepOn.value += ((off && !still ? 0.34 : 0) - shared.sweepOn.value) * Math.min(1, seconds * 2);
      if (flying) { heights.push(up); if (heights.length > 400) heights.shift(); } seen = up; },
    draw(time, seconds) {
      if (resize) { resize = false; size(); } const s = shared; s.time.value = time / 1000 % 1000;
      if (wave) { const t = clamp((time - wave.start) / wave.ms, 0, 1), e = t * t * (1.6 - 0.6 * t); s.wave.value.w = e * wave.far; s.edgeOn.value = Math.sin(Math.PI * Math.min(1, t * 1.02)) * 1.1; if (t >= 1) { s.wave.value.w = 99; s.edgeOn.value = 0; wave = null; } }
      if (ping) { const t = (time - ping.start) / 1000; s.ping.value.set(ping.p.x, ping.p.y, ping.p.z, t < 2.6 ? 0.05 + t * 2.4 : -1); if (t >= 2.6) ping = null; }
      if (!wave || time > wave.start) settle(1 - Math.exp(-seconds * 2.6));
      if (pose.from) { const t = clamp((time - pose.start) / pose.ms, 0, 1), e = ease(t); camera.position.lerpVectors(pose.from, pose.eye, e); camera.position.y += Math.sin(Math.PI * e) * pose.lift; controls.target.lerpVectors(pose.look, pose.to, e); if (t === 1) pose.from = null; }
      else if (follow) { const [eye, to] = VIEWS[follow](here).slice(0, 2).map(at), k = 1 - Math.exp(-seconds * 5); camera.position.lerp(eye, k); controls.target.lerp(to, 1 - Math.exp(-seconds * 9)); }
      controls.update(); kick *= Math.exp(-seconds * 3.2); wideNow += (wide - wideNow) * (1 - Math.exp(-seconds * 3)); camera.fov = wideNow + (still ? 0 : kick * 2.2 + (follow ? Math.min(speed, 2.5) * 4 : 0)); camera.updateProjectionMatrix();
      for (const w of walls) w.group.visible = v0.subVectors(camera.position, w.spot).dot(w.inward) > 0;
      group('above').visible = camera.position.y < H; const u = shot.fixed;
      u.toneMappingExposure.value = now.exposure; u.plain.value = now.plain; u.beamOn.value = now.beam; u.lampOn.value = now.lamp; u.high.value.copy(now.high); u.low.value.copy(now.low); u.lit.value = lastUp * now.glow * 0.004; u.speed.value = follow ? Math.min(speed, 3) : 0; dust.material.uniforms.day.value = now.dust; dust.visible = now.dust > 0.03; mirror.visible = now.plain < 0.5 && quality > 0.6; puff.visible = wash > 0.01;
      for (const m of own) m.envMapIntensity = now.drone;
      if (time - drewScreens > 120) { drewScreens = time; drawScreens(time / 1000); }
      shot.draw(scene, camera); renderer.clearDepth(); renderer.render(over, camera);
      // A slow computer gets fewer dots, then less glow. Not fewer pictures.
      if (seconds > 0.03 && seconds < 2) { if (++slow > 40 && quality > 0.45) { quality -= 0.15; slow = 0; resize = true; shot.glow = quality > 0.6; } } else slow = Math.max(0, slow - 1);
    },
    /* On the screen, in pixels, or null when it's behind you. */
    spot(p) { v0.copy(at(p)).project(camera); if (v0.z > 1) return null; const b = canvas.getBoundingClientRect(); return [(v0.x + 1) / 2 * b.width, (1 - v0.y) / 2 * b.height]; },
    /* What the pointer is on: the drone, the ring on the floor under it, or a piece of furniture. */
    what(x, y, p, goal, flying) {
      const b = canvas.getBoundingClientRect(), near = (q, r) => { const s = api.spot(q); return s && Math.hypot(s[0] - (x - b.left), s[1] - (y - b.top)) < r; };
      if (near([p[0], p[1], p[2] + 0.014 * scale], 50)) return {kind: 'drone'};
      ray.setFromCamera(ndc(x, y), camera);
      if (flying && ray.intersectObject(puckFill).length) return {kind: 'floor'};
      const a = back(ray.ray.origin), to = back(ray.ray.at(14, new THREE.Vector3())), found = things.map(t => [hits(a, to, t.box), t.name]).filter(q => q[0] !== null).sort((q, r) => q[0] - r[0])[0]; return found ? {kind: 'thing', name: found[1]} : null;
    },
    /* Where the hand is: on an upright sheet through `through` that faces you, or on the level floor. */
    hand(x, y, through, level) {
      const n = level ? new THREE.Vector3(0, 1, 0) : camera.getWorldDirection(new THREE.Vector3()).setY(0).normalize(); if (!n.lengthSq()) n.set(1, 0, 0);
      plane.setFromNormalAndCoplanarPoint(n, at(through)); ray.setFromCamera(ndc(x, y), camera); const q = ray.ray.intersectPlane(plane, new THREE.Vector3()); return q && q.distanceTo(camera.position) < 30 ? back(q) : null;
    },
    turning(on) { controls.enabled = on; },
    stop() { controls.dispose(); mirror.dispose(); shot.stop(); cube.dispose(); pmrem.dispose(); renderer.dispose(); }, camera, renderer, scene};

  /* The two monitors on the desk show this flight: its height, and the room from above. */
  function drawScreens(t) {
    const [{c: a, t: ta}, {c: b, t: tb}] = screens, W = 640, high = 360;
    a.fillStyle = '#0b1030'; a.fillRect(0, 0, W, high); a.strokeStyle = 'rgba(120,145,255,.22)'; a.lineWidth = 1; for (let n = 1; n < 8; n++) { a.beginPath(); a.moveTo(40, 70 + n * 33); a.lineTo(W - 30, 70 + n * 33); a.stroke(); }
    a.fillStyle = '#dfe5ff'; a.font = '600 26px Onest, sans-serif'; a.fillText('Height', 40, 48); a.textAlign = 'right'; a.font = '700 44px Gabarito, sans-serif'; a.fillText(Math.max(seen, 0).toFixed(2) + ' m', W - 30, 54); a.textAlign = 'left';
    a.strokeStyle = '#6f8dff'; a.lineWidth = 4; a.beginPath(); heights.forEach((z, n) => { const x = 40 + n / 400 * (W - 70), y = 330 - clamp(z / 1.8, 0, 1) * 240; n ? a.lineTo(x, y) : a.moveTo(x, y); }); a.stroke();
    b.fillStyle = '#10121c'; b.fillRect(0, 0, W, high); const px = x => 60 + (x - B) * 64, py = y => 62 + (S - y) * 62; b.strokeStyle = '#43508f'; b.lineWidth = 3; b.strokeRect(px(B), py(S), (room.far_x - B) * 64, (S - D) * 62); b.fillStyle = 'rgba(111,141,255,.16)'; for (const {box: [x, y]} of things) b.fillRect(px(x[0]), py(Math.min(y[1], S)), (x[1] - x[0]) * 64, (Math.min(y[1], S) - y[0]) * 62);
    b.strokeStyle = '#8fa4ff'; for (const [x, y] of room.marks) { b.beginPath(); b.moveTo(px(x) - 7, py(y) - 7); b.lineTo(px(x) + 7, py(y) + 7); b.moveTo(px(x) + 7, py(y) - 7); b.lineTo(px(x) - 7, py(y) + 7); b.stroke(); }
    b.fillStyle = '#ffb27f'; b.beginPath(); b.arc(px(here[0]), py(here[1]), 9, 0, 7); b.fill(); b.globalAlpha = 1 - t % 1; b.strokeStyle = '#ffb27f'; b.beginPath(); b.arc(px(here[0]), py(here[1]), 9 + t % 1 * 26, 0, 7); b.stroke(); b.globalAlpha = 1; ta.needsUpdate = tb.needsUpdate = true; }

  /* Draw every kind of thing once, in every look. The first time a browser draws something new it can
     stop for a moment, and that must not happen in the air: a page that stands still lands the drone. */
  size(); view('house', true); camera.updateMatrixWorld(); drawScreens(0);
  for (const name of ['night', 'blueprint', 'day']) {
    lookName = ''; api.theme(name, true); for (const o of [drone, shade, ribbon, path, puff, dust, mirror]) o.visible = false; for (const w of walls) w.group.visible = true; scene.environment = null;
    six.update(renderer, scene); shines[name] = pmrem.fromCubemap(cube.texture).texture; for (const o of [drone, shade, ribbon, path, puff, dust, mirror]) o.visible = true; wear();
    ribbon.follow([new THREE.Vector3(), new THREE.Vector3(1, 1, 1), new THREE.Vector3(1, 2, 1)], camera); boxLines.visible = limit.visible = puck.visible = string.visible = true; for (const q of stations) q.line.visible = true; fans.visible = true;
    shot.draw(scene, camera); renderer.render(over, camera);
  }
  path.visible = fans.visible = boxLines.visible = limit.visible = puck.visible = string.visible = ribbon.visible = false; for (const q of stations) q.line.visible = false;
  return api;
}
