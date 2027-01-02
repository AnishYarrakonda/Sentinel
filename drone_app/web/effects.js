/* What makes the 3D room look real: how the worked-out light is put on things, and what happens to the
   whole picture at the end (glow, sunbeams, lens). Only for looks. */

import * as THREE from './lib/three.js';
import {UnrealBloomPass} from './lib/UnrealBloomPass.js';
import {FullScreenQuad} from './lib/Pass.js';

const v3 = () => ({value: new THREE.Vector3()}), num = (v = 0) => ({value: v});

/* Shared by everything in the room. from/to: the theme before and after a wave has passed. */
export const shared = {
  dayFrom: v3(), dayTo: v3(), nightFrom: v3(), nightTo: v3(), lines: {value: new THREE.Vector2()},      // lines: how much of a blueprint, before and after
  wave: {value: new THREE.Vector4(0, 0, 0, 99)}, edge: {value: new THREE.Color()}, edgeOn: num(),
  ping: {value: new THREE.Vector4(0, 0, 0, -1)}, time: num(), drone: v3(), wash: num(),
  sweepAt: {value: [new THREE.Vector3(), new THREE.Vector3()]}, sweepWay: {value: [new THREE.Vector3(1, 0, 0), new THREE.Vector3(1, 0, 0)]}, sweepAim: {value: [new THREE.Vector3(), new THREE.Vector3()]}, sweepOn: num(),
  ink: {value: new THREE.Color('#1d34c4')}};

const HEAD = `
  uniform vec3 dayFrom, dayTo, nightFrom, nightTo, edge, drone, ink; uniform vec2 lines; uniform vec4 wave, ping; uniform float edgeOn, time, wash, sweepOn, glowDay, glowNight, dayMost, nightMost;
  uniform vec3 sweepAt[2], sweepWay[2], sweepAim[2]; uniform sampler2D nightMap; varying vec3 vWorld;
  float passed() { return 1.0 - smoothstep(wave.w - 0.35, wave.w, distance(vWorld, wave.xyz)); }`;

/* A material whose light comes from the two light maps (sun and lamps), not from lamps worked out live. */
export function baked(settings, {night, dayMost, nightMost, glowDay = 0, glowNight = 0, carpet = false}) {
  const m = new THREE.MeshStandardMaterial(settings);
  m.onBeforeCompile = s => {
    Object.assign(s.uniforms, shared, {nightMap: {value: night}, dayMost: num(dayMost), nightMost: num(nightMost), glowDay: num(glowDay), glowNight: num(glowNight)});
    s.vertexShader = s.vertexShader.replace('#include <common>', '#include <common>\nvarying vec3 vWorld;').replace('#include <project_vertex>', '#include <project_vertex>\nvWorld = (modelMatrix * vec4(transformed, 1.0)).xyz;');
    s.fragmentShader = s.fragmentShader.replace('#include <common>', '#include <common>' + HEAD)
      .replace('#include <map_fragment>', `#include <map_fragment>
        ${carpet ? `{ vec3 wide = texture2D(map, vMapUv * 0.137 + 0.31).rgb, wider = texture2D(map, vMapUv.yx * 0.031).rgb;          // no two spots look the same
          diffuseColor.rgb *= 0.62 + 0.52 * wide.r / 0.6 * 0.72 + 0.1 * wider.r;
          float r = distance(vWorld.xz, drone.xz), k = wash * exp(-r * r * 9.0);            // the air from the propellers combs the carpet
          diffuseColor.rgb *= 1.0 + k * (0.16 * sin(r * 62.0 - time * 21.0 + 3.0 * sin(atan(vWorld.z - drone.z, vWorld.x - drone.x) * 5.0 + time * 2.0)) - 0.05); }` : ''}`)
      .replace('#include <lights_fragment_maps>', `
        float gone = passed();
        vec3 byDay = pow(texture2D(lightMap, vLightMapUv).rgb, vec3(2.2)) * dayMost, byNight = pow(texture2D(nightMap, vLightMapUv).rgb, vec3(2.2)) * nightMost;
        vec3 falls = byDay * mix(dayFrom, dayTo, gone) + byNight * mix(nightFrom, nightTo, gone);
        #if defined(RE_IndirectDiffuse)
          irradiance += falls * PI;
        #endif
        #if defined(USE_ENVMAP) && defined(RE_IndirectSpecular)
          radiance += getIBLRadiance(geometryViewDir, geometryNormal, material.roughness) * clamp(dot(falls, vec3(0.5)) * 2.2, 0.06, 1.0);
        #endif`)
      .replace('#include <opaque_fragment>', `
        outgoingLight += diffuseColor.rgb * (glowDay * mix(dayFrom, dayTo, gone) + glowNight * mix(nightFrom, nightTo, gone) * vec3(1.0, 0.66, 0.36));
        float plain = mix(lines.x, lines.y, gone);
        if (plain > 0.001) { vec3 n = abs(normalize(cross(dFdx(vWorld), dFdy(vWorld))) + 1e-6);
          vec3 paper = ink * (0.72 + 0.34 * n.y + 0.14 * n.x); outgoingLight = mix(outgoingLight, paper, plain); }
        float far = distance(vWorld, wave.xyz) - wave.w; outgoingLight += edge * edgeOn * (exp(-far * far * 900.0) * 3.0 + exp(-far * far * 26.0) * 0.35 * step(far, 0.0));
        float ring = distance(vWorld, ping.xyz) - ping.w; if (ping.w > 0.0) outgoingLight += edge * exp(-ring * ring * 420.0) * 1.1 * exp(-ping.w * 0.75);
        for (int i = 0; i < 2; i++) { vec3 d = vWorld - sweepAt[i]; float off = dot(d, sweepWay[i]), ahead = dot(normalize(d), sweepAim[i]);          // where a base station's sweep is now
          outgoingLight += edge * sweepOn * smoothstep(0.35, 0.6, ahead) * (exp(-off * off * 24000.0) * 1.5 + exp(-abs(off) * 16.0) * step(0.0, off) * 0.1) / (1.0 + dot(d, d) * 0.06); }
        if (any(isnan(outgoingLight)) || any(isinf(outgoingLight))) outgoingLight = vec3(0.0);                  // one bad dot would spread through the glow
        outgoingLight = min(outgoingLight, vec3(40.0));
        #include <opaque_fragment>`);
  };
  m.customProgramCacheKey = () => 'baked' + carpet;
  return m;
}

/* The whole picture: drawn with bright lights kept bright, then glow, beams, film colors, a little lens. */
export function makePicture(renderer, beam, globes) {
  const target = new THREE.WebGLRenderTarget(4, 4, {type: THREE.HalfFloatType, samples: 4, depthTexture: new THREE.DepthTexture(4, 4, THREE.UnsignedIntType)});
  const bloom = new UnrealBloomPass(new THREE.Vector2(4, 4), 0.32, 0.75, 1.05), fixed = {
    picture: {value: target.texture}, depth: {value: target.depthTexture}, unproject: {value: new THREE.Matrix4()}, eye: v3(), one: {value: new THREE.Vector2()},
    toneMappingExposure: num(1), time: shared.time, plain: num(), high: {value: new THREE.Color()}, low: {value: new THREE.Color()}, beamOn: num(), lampOn: num(), lens: num(1), speed: num(),
    sun: {value: beam.sun}, doorway: {value: new THREE.Vector4(...beam.gap, 0.05, beam.top)}, doorAt: num(beam.at), globes: {value: globes}, drone: shared.drone, lit: num(), edge: shared.edge};
  const last = new FullScreenQuad(new THREE.ShaderMaterial({uniforms: fixed, depthTest: false, depthWrite: false, toneMapped: false,
    vertexShader: 'varying vec2 at; void main() { at = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }',
    fragmentShader: `
      #include <common>
      #include <tonemapping_pars_fragment>
      varying vec2 at; uniform sampler2D picture, depth; uniform mat4 unproject; uniform vec3 eye, high, low, sun, drone, edge; uniform vec3 globes[2]; uniform vec2 one; uniform vec4 doorway;
      uniform float time, plain, beamOn, lampOn, lens, doorAt, lit, speed;
      float grid(vec2 p, float size) { vec2 q = p / size, w = fwidth(q), g = abs(fract(q - 0.5) - 0.5) / max(w, 1e-5); return (1.0 - min(min(g.x, g.y), 1.0)) * clamp(1.0 - max(w.x, w.y) * 3.0, 0.0, 1.0); }
      vec3 spot(vec2 p, float d) { vec4 q = unproject * vec4(vec3(p, d) * 2.0 - 1.0, 1.0); return q.xyz / q.w; }
      float soft(vec3 p) { vec3 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f); vec2 o = vec2(0.0, 1.0);
        #define R(c) rand((i.xy + (c).xy) + (i.z + (c).z) * 17.3)
        return mix(mix(mix(R(o.xxx), R(o.yxx), f.x), mix(R(o.xyx), R(o.yyx), f.x), f.y), mix(mix(R(o.xxy), R(o.yxy), f.x), mix(R(o.xyy), R(o.yyy), f.x), f.y), f.z); }
      /* How much of this line of sight is inside the sunbeam. Slide everything back along the sun to the door: there the beam is a plain box. */
      float inBeam(vec3 a, vec3 b, out vec3 mid) {
        vec3 d = b - a, s = vec3(sun.x / -sun.z, sun.y / -sun.z, 0.0); float a0 = doorAt - (a.z), dz = -d.z;          // z here is -y of the room, the door is at z = doorAt
        vec3 p = vec3(a.x - s.x * a0, a.y - s.y * a0, a0), q = vec3(d.x - s.x * dz, d.y - s.y * dz, dz);
        vec3 lo = (vec3(doorway.x, doorway.z, 0.0) - p) / q, hi = (vec3(doorway.y, doorway.w, 9.0) - p) / q, n = min(lo, hi), f = max(lo, hi);
        float t0 = max(max(n.x, n.y), max(n.z, 0.0)), t1 = min(min(f.x, f.y), min(f.z, 1.0)); mid = a + d * (t0 + t1) * 0.5; return max(t1 - t0, 0.0) * length(d); }
      float around(vec3 a, vec3 b, vec3 lamp) { vec3 d = b - a; float l = length(d); d /= l; vec3 q = a - lamp; float k = dot(d, q), c = sqrt(max(dot(q, q) - k * k, 0.002)); return (atan((l + k) / c) - atan(k / c)) / c; }
      void main() {
        vec2 mid = at - 0.5; float far = dot(mid, mid); vec2 pull = mid * far * (0.0035 + 0.006 * speed) * lens;
        vec3 c = vec3(texture2D(picture, at - pull).r, texture2D(picture, at).g, texture2D(picture, at + pull).b); float d = texture2D(depth, at).x; vec3 w = spot(at, d);
        vec3 sky = mix(low, high, smoothstep(0.0, 1.0, at.y)); if (d >= 1.0) c = vec3(0.0);
        if (beamOn > 0.0) { vec3 m; float k = inBeam(eye, w, m); if (k > 0.0) c += vec3(1.0, 0.86, 0.66) * beamOn * k * (0.35 + 0.65 * soft(m * vec3(5.0, 5.0, 5.0) + vec3(time * 0.11, -time * 0.05, time * 0.07))) * exp(-max(0.0, doorAt - m.z) * 0.16); }
        if (lampOn > 0.0) for (int i = 0; i < 2; i++) c += vec3(1.0, 0.55, 0.24) * lampOn * around(eye, w, globes[i]);
        if (lit > 0.0) c += edge * lit * around(eye, w, drone);
        vec3 film = AgXToneMapping(c); film = pow(film, vec3(1.0)); film = mix(vec3(dot(film, vec3(0.2126, 0.7152, 0.0722))), film, 1.22); film = mix(film, film * film * (3.0 - 2.0 * film), 0.35);
        vec3 paper = c;
        if (plain > 0.001) { float e = 0.0, z0 = distance(eye, w); vec3 c0 = texture2D(picture, at).rgb;
          for (int i = 0; i < 4; i++) { vec2 o = (i == 0 ? vec2(1.0, 0.0) : i == 1 ? vec2(0.0, 1.0) : i == 2 ? vec2(1.0, 1.0) : vec2(1.0, -1.0)) * one * 1.1;
            vec3 a = spot(at + o, texture2D(depth, at + o).x), b = spot(at - o, texture2D(depth, at - o).x);
            e = max(e, smoothstep(0.012, 0.03, abs(distance(eye, a) + distance(eye, b) - 2.0 * z0) / z0)); e = max(e, 0.75 * smoothstep(0.02, 0.07, length(texture2D(picture, at + o).rgb - texture2D(picture, at - o).rgb))); }
          vec3 n = abs(normalize(cross(dFdx(w), dFdy(w)) + 1e-9)); vec2 g = n.y > 0.6 ? w.xz : n.x > 0.6 ? w.zy : w.xy; if (d < 1.0 && max(n.x, max(n.y, n.z)) > 0.9) c0 += vec3(0.05, 0.08, 0.19) * grid(g, 0.5) + vec3(0.012, 0.02, 0.05) * grid(g, 0.1);
          paper = mix(c0, vec3(0.86, 0.91, 1.0), e * (d >= 1.0 ? 0.0 : 1.0) * (0.35 + 0.65 * exp(-z0 * 0.1))); }
        c = mix(film, paper, plain); if (d >= 1.0) c += sky;
        c *= 1.0 - far * 0.62 * lens * (1.0 - plain * 0.5); c = sRGBTransferOETF(vec4(max(c, 0.0), 1.0)).rgb; c += (rand(at * 917.0 + fract(time) * 31.0) - 0.5) * 0.022 * lens;
        gl_FragColor = vec4(c, 1.0); }`}));
  return {target, bloom, fixed, glow: true,
    size(w, h) { target.setSize(w, h); bloom.setSize(w, h); fixed.one.value.set(1 / w, 1 / h); },
    draw(scene, camera) {
      renderer.setRenderTarget(target); renderer.clear(); renderer.render(scene, camera);
      if (this.glow && fixed.plain.value < 0.5) bloom.render(renderer, null, target, 0, false);
      fixed.unproject.value.multiplyMatrices(camera.matrixWorld, camera.projectionMatrixInverse); fixed.eye.value.copy(camera.position);
      renderer.setRenderTarget(null); last.render(renderer); },
    stop() { target.dispose(); bloom.dispose(); last.dispose(); }};
}

/* Dust in the air: it drifts, lights up in the sunbeam, and blows away from the propellers. */
export function makeDust(beam, count = 900) {
  const at = new Float32Array(count * 3), own = new Float32Array(count * 2);
  for (let n = 0; n < count; n++) { at.set([-1.5 + Math.random() * 7, Math.random() * 2.35, 1.95 - Math.random() * 3.9], n * 3); own.set([Math.random() * 6.3, 0.4 + Math.random() ** 3 * 1.5], n * 2); }
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(at, 3)); g.setAttribute('own', new THREE.BufferAttribute(own, 2));
  const m = new THREE.ShaderMaterial({transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, uniforms: {time: shared.time, drone: shared.drone, wash: shared.wash, sun: {value: beam.sun}, doorway: {value: new THREE.Vector4(...beam.gap, 0.05, beam.top)}, doorAt: num(beam.at), high: num(800), day: num(1), color: {value: new THREE.Color('#ffe9c9')}},
    vertexShader: `attribute vec2 own; uniform float time, wash, doorAt, high, day; uniform vec3 drone, sun; uniform vec4 doorway; varying float shine;
      void main() { vec3 p = position + 0.16 * vec3(sin(time * 0.13 + own.x), sin(time * 0.17 + own.x * 2.0), cos(time * 0.11 + own.x * 3.0)); vec3 d = p - drone; float r = length(d.xz) + 0.01;
        float push = wash * exp(-dot(d, d) * 2.2); p.xz += d.xz / r * push * 0.35; p.y += push * 0.12 * sin(time * 5.0 + own.x);
        float a = doorAt - p.z; vec2 o = vec2(p.x - sun.x / -sun.z * a, p.y - sun.y / -sun.z * a); float inside = smoothstep(doorway.x - 0.04, doorway.x + 0.03, o.x) * smoothstep(doorway.y + 0.04, doorway.y - 0.03, o.x) * step(doorway.z, o.y) * step(o.y, doorway.w);
        shine = day * (inside * 2.6 + 0.05) + push * 0.5; shine *= 0.6 + 0.4 * sin(time * 1.3 + own.x * 9.0); vec4 q = modelViewMatrix * vec4(p, 1.0); gl_Position = projectionMatrix * q; gl_PointSize = clamp(high * 0.0042 * own.y / -q.z, 1.0, 9.0); }`,
    fragmentShader: 'uniform vec3 color; varying float shine; void main() { float r = length(gl_PointCoord - 0.5) * 2.0; gl_FragColor = vec4(color * shine * smoothstep(1.0, 0.1, r) * 0.55, 1.0); }'});
  const p = new THREE.Points(g, m); p.frustumCulled = false; return p;
}

/* Carpet dust that the propellers push out along the floor. */
export function makeWash(count = 420) {
  const own = new Float32Array(count * 4); for (let n = 0; n < count * 4; n++) own[n] = Math.random();
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(new Float32Array(count * 3), 3)); g.setAttribute('own', new THREE.BufferAttribute(own, 4));
  const m = new THREE.ShaderMaterial({transparent: true, depthWrite: false, uniforms: {time: shared.time, drone: shared.drone, wash: shared.wash, high: num(800), color: {value: new THREE.Color('#e9dcc8')}},
    vertexShader: `attribute vec4 own; uniform float time, wash, high; uniform vec3 drone; varying float seen;
      void main() { float t = fract(own.x + time * (0.5 + own.y * 0.7)), a = own.z * 6.2832 + t * (own.w - 0.5) * 1.6, r = 0.07 + 0.78 * pow(t, 0.7) * (0.6 + 0.6 * own.w);
        vec3 p = vec3(drone.x + cos(a) * r, 0.008 + 0.15 * t * t * own.y + 0.03 * sin(t * 9.0 + own.w * 6.0) * t, drone.z + sin(a) * r); seen = wash * (1.0 - t) * smoothstep(0.0, 0.12, t); vec4 q = modelViewMatrix * vec4(p, 1.0); gl_Position = projectionMatrix * q; gl_PointSize = clamp(high * (0.006 + 0.022 * t * own.y) / -q.z, 1.0, 60.0); }`,
    fragmentShader: 'uniform vec3 color; varying float seen; void main() { float r = length(gl_PointCoord - 0.5) * 2.0; gl_FragColor = vec4(color, seen * 0.3 * smoothstep(1.0, 0.0, r)); }'});
  const p = new THREE.Points(g, m); p.frustumCulled = false; return p;
}

/* The ribbon of light behind the drone. */
export function makeRibbon(most = 220) {
  const at = new Float32Array(most * 6), along = new Float32Array(most * 4), index = [];
  for (let n = 0; n < most; n++) { if (n) { const k = n * 2; index.push(k - 2, k - 1, k, k - 1, k + 1, k); } }
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(at, 3)); g.setAttribute('along', new THREE.BufferAttribute(along, 2)); g.setIndex(index); g.setDrawRange(0, 0);
  const m = new THREE.ShaderMaterial({transparent: true, depthWrite: false, side: THREE.DoubleSide, uniforms: {head: {value: new THREE.Color()}, tail: {value: new THREE.Color()}, bright: num(1)},
    vertexShader: 'attribute vec2 along; varying vec2 a; void main() { a = along; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
    fragmentShader: 'uniform vec3 head, tail; uniform float bright; varying vec2 a; void main() { float across = clamp(1.0 - abs(a.y * 2.0 - 1.0), 0.0, 1.0), k = a.x * a.x; gl_FragColor = vec4(mix(tail, head, a.x) * bright * (1.0 + 2.2 * pow(across, 5.0)), k * pow(across, 1.3) * 0.9); }'});
  const mesh = new THREE.Mesh(g, m), dir = new THREE.Vector3(), side = new THREE.Vector3(), eye = new THREE.Vector3(); mesh.frustumCulled = false;
  mesh.follow = (points, camera) => { const count = Math.min(points.length, most); for (let n = 0; n < count; n++) { const p = points[n]; dir.subVectors(points[Math.min(n + 1, count - 1)], points[Math.max(n - 1, 0)]); side.crossVectors(dir, eye.subVectors(camera.position, p)); const l = side.length(); side.multiplyScalar(l > 1e-9 ? 0.02 * (0.2 + 0.8 * n / count) / l : 0);
      at.set([p.x + side.x, p.y + side.y, p.z + side.z, p.x - side.x, p.y - side.y, p.z - side.z], n * 6); along.set([n / (count - 1 || 1), 0, n / (count - 1 || 1), 1], n * 4); }
    g.setDrawRange(0, Math.max(0, count - 1) * 6); g.attributes.position.needsUpdate = g.attributes.along.needsUpdate = true; };
  return mesh;
}
