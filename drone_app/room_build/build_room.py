"""Builds the 3D room for the drone app, and works out its light with Blender.

    uv run --python 3.13 --with bpy==5.2.6 --with pillow python drone_app/room_build/build_room.py

A person only runs this after a measurement in shared/settings.toml changed. It takes about 15 minutes and
writes drone_app/web/room/. The app itself never needs Blender.

The room's size, the base stations and the furniture's places come from shared/settings.toml. The shapes
are made here by hand from what the room looks like. No photo is used or saved. Everything that isn't in
the settings is a guess and only there to look at.

Meters, in X 1's own numbers: x toward the printer, y toward the side door, z up.
"""

import argparse
import base64
import json
import math
import random
import sys
import tempfile
import time
from pathlib import Path

import bpy                                           # first: the next one comes with it
import bmesh
import numpy as np
from mathutils import Matrix, Vector
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE)]

import paints                                        # noqa: E402
from drone_app.setups import room_to_draw            # noqa: E402
from shared.settings import load                     # noqa: E402

OUT = HERE.parent / 'web' / 'room'
ROOM = room_to_draw(load())
H, B, C, F = ROOM['ceiling'], ROOM['blank_x'], ROOM['corner_x'], ROOM['far_x']
D, S, O = ROOM['desk_y'], ROOM['side_y'], ROOM['wide_y']
SUN = Vector((-0.60, 0.67, -0.47)).normalized()      # the way the sunlight travels, through the sliding door
DOOR = (2.86, 4.96, 2.08)                            # the sliding door: from x, to x, height
WINDOWS = [(-1.45, -0.1), (1.7, 2.9)]                # in the far wall, along y
SILL, HEAD = 0.84, 2.06

# name: color, pattern and its size in meters, how rough, how much like metal, how much it glows by day, by night
MATERIALS = {
    'carpet': dict(pattern='carpet', size=0.62, rough=1.0), 'ceiling': dict(pattern='ceiling', size=1.5, rough=1.0),
    'wall': dict(pattern='wall', size=0.7, rough=0.9), 'trim': dict(color='#ece8e0', rough=0.42),
    'door': dict(color='#e6e1d8', rough=0.45), 'slat': dict(color='#e9e5dc', rough=0.6, day=0.62),
    'blind': dict(color='#efece4', rough=0.6, day=0.85), 'glass': dict(color='#dfeaf5', rough=0.1, day=2.6),
    'frame': dict(color='#cfd0d2', rough=0.35), 'nickel': dict(color='#a59c8f', rough=0.3, metal=1),
    'brass': dict(color='#b98c42', rough=0.28, metal=1), 'steel': dict(color='#b6b8bc', rough=0.28, metal=1),
    'bowl': dict(color='#cfc6b6', rough=0.35, night=0.95), 'globe': dict(color='#e9e5dd', rough=0.3, night=1.9),
    'plastic': dict(color='#dfddd8', rough=0.4), 'black': dict(color='#17171a', rough=0.5), 'desk': dict(color='#1d1b1d', rough=0.32),
    'grey': dict(color='#8a8c91', rough=0.55), 'belt': dict(color='#202022', rough=0.95), 'cloth': dict(pattern='cloth', size=0.16, rough=0.95),
    'cherry': dict(pattern='cherry', size=0.9, rough=0.25), 'oak': dict(pattern='oak', size=0.9, rough=0.38),
    'sheet': dict(pattern='sheet', size=0.62, rough=0.95), 'fleece': dict(pattern='fleece', size=0.5, rough=1.0),
    'pillow': dict(color='#d9d2c4', rough=0.95), 'board': dict(pattern='board', size=0.4, rough=0.9), 'screen1': dict(color='#050507', rough=0.18),
    'screen2': dict(color='#050507', rough=0.18), 'led': dict(color='#36d17c', rough=0.5, day=1.0, night=1.6), 'bag': dict(color='#1f4f7c', rough=0.6),
    'rug': dict(color='#d8d4cc', rough=1.0), 'book1': dict(color='#33496b', rough=0.7), 'book2': dict(color='#a5543a', rough=0.7),
    'book3': dict(color='#d9cfba', rough=0.7), 'face': dict(color='#0a0a0c', rough=0.06)}
MIRROR = None
made = []                                            # every object, with its material, its group and its atlas
where = {'group': '', 'atlas': 'things'}             # group: what hides together, such as one wall


# ---------- shapes ----------

def add(verts, faces, material, smooth=False, grain=None, weld=True):
    mesh = bpy.data.meshes.new(material)
    mesh.from_pydata([tuple(v) for v in verts], [], faces)
    ob = bpy.data.objects.new(material, mesh)
    bpy.context.collection.objects.link(ob)
    bm = bmesh.new()
    bm.from_mesh(mesh)
    if weld:
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-6)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = smooth
    ob['material'], ob['group'], ob['atlas'], ob['grain'] = material, where['group'], where['atlas'], -1 if grain is None else grain
    made.append(ob)
    return ob


def finish(ob, bevel=0.0, segments=3, angle=40, smooth=0):
    if smooth:
        m = ob.modifiers.new('s', 'SUBSURF')
        m.levels = m.render_levels = smooth
    if bevel:
        m = ob.modifiers.new('b', 'BEVEL')
        m.width, m.segments, m.limit_method, m.angle_limit = bevel, segments, 'ANGLE', math.radians(angle)
        m.harden_normals = False
        for p in ob.data.polygons:
            p.use_smooth = True
        m = ob.modifiers.new('n', 'WEIGHTED_NORMAL')
        m.keep_sharp = True
    return ob


def box(x, y, z, material, r=0.004, turn=0.0, lean=(0, 0), grain=None, smooth=0):
    """A box from its edges, with soft corners. turn: around z. lean: around x and y. All in radians."""
    mid = Vector([(a + b) / 2 for a, b in (x, y, z)])
    half = [(b - a) / 2 for a, b in (x, y, z)]
    v = [(sx * half[0], sy * half[1], sz * half[2]) for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)]
    ob = add(v, [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)], material,
             grain=int(np.argmax(half)) if grain is None else grain)
    ob.data.transform(Matrix.Translation(mid) @ Matrix.Rotation(turn, 4, 'Z') @ Matrix.Rotation(lean[0], 4, 'X') @ Matrix.Rotation(lean[1], 4, 'Y'))
    small = min(half)
    return finish(ob, min(r, *[h * 0.9 for h in half]), 3 if small > 0.03 else 2 if small > 0.012 else 1, smooth=smooth) if r else ob


def lathe(profile, at, material, n=40, up=(0, 0, 1), smooth=True):
    """Spins a profile [(radius, height), ...] around an axis."""
    turn = Vector((0, 0, 1)).rotation_difference(Vector(up)).to_matrix()
    v, f = [], []
    for r, h in profile:
        for k in range(n):
            t = 2 * math.pi * k / n
            v.append(Vector(at) + turn @ Vector((r * math.cos(t), r * math.sin(t), h)))
    for i in range(len(profile) - 1):
        for k in range(n):
            f.append((i * n + k, i * n + (k + 1) % n, (i + 1) * n + (k + 1) % n, (i + 1) * n + k))
    ob = add(v, f, material, smooth)
    if smooth:
        sharp(ob)
    return ob


def sharp(ob, angle=35):
    """Smooth, but keeps real edges crisp."""
    m = ob.modifiers.new('e', 'EDGE_SPLIT')
    m.split_angle = math.radians(angle)
    return ob


def rod(a, b, r, material, n=14):
    a, b = Vector(a), Vector(b)
    long = (b - a).length
    return lathe([(0, 0), (r, 0), (r, long), (0, long)], a, material, n, b - a)


def ball(at, r, material, squash=1.0, n=24):
    return lathe([(r * math.sin(math.pi * k / 12), -r * squash * math.cos(math.pi * k / 12)) for k in range(13)], at, material, n)


def pipe(points, r, material, n=8, soft=True):
    """A bent tube through the points: cables, chair arms."""
    curve = bpy.data.curves.new('pipe', 'CURVE')
    curve.dimensions, curve.bevel_depth, curve.bevel_resolution, curve.resolution_u = '3D', r, max(1, n // 4), 8
    line = curve.splines.new('NURBS' if soft else 'POLY')
    line.points.add(len(points) - 1)
    for p, q in zip(line.points, points):
        p.co = (*q, 1)
    if soft:
        line.use_endpoint_u, line.order_u = True, 4
    ob = bpy.data.objects.new('pipe', curve)
    bpy.context.collection.objects.link(ob)
    mesh = bpy.data.meshes.new_from_object(ob.evaluated_get(bpy.context.evaluated_depsgraph_get()))
    bpy.data.objects.remove(ob)
    v, f = [tuple(p.co) for p in mesh.vertices], [tuple(p.vertices) for p in mesh.polygons]
    return add(v, f, material, True)


def surface(nx, ny, place, material, thick=0.0, smooth=0):
    """A bent sheet. place(u, v), both from 0 to 1, gives each spot."""
    v = [place(i / (nx - 1), j / (ny - 1)) for j in range(ny) for i in range(nx)]
    f = [(j * nx + i, j * nx + i + 1, (j + 1) * nx + i + 1, (j + 1) * nx + i) for j in range(ny - 1) for i in range(nx - 1)]
    ob = add(v, f, material, True, weld=False)
    if thick:
        m = ob.modifiers.new('t', 'SOLIDIFY')
        m.thickness, m.offset = thick, 0
    if smooth:
        finish(ob, smooth=smooth)
    return ob


# ---------- the room itself ----------

def group(name, atlas=None):
    where['group'] = name
    where['atlas'] = atlas or ('shell' if name else 'things')


def wall_with_holes(name, along, flat, way, holes):
    """A wall along x or y at `flat`, `way` is the side the room is on. holes: (from, to, low, high)."""
    group(name)
    a0, a1 = along
    t = 0.12
    deep = (flat - t, flat) if way > 0 else (flat, flat + t)
    spans, last = [], a0
    for h0, h1, low, high in sorted(holes):
        spans += [(last, h0, 0, H), (h0, h1, high, H)] + ([(h0, h1, 0, low)] if low > 0 else [])
        last = h1
    spans.append((last, a1, 0, H))
    for p, q, low, high in spans:
        if q - p > 1e-4:
            x, y = ((p, q), deep) if name in ('desk', 'side', 'wide') else (deep, (p, q))
            box(x, y, (low, high), 'wall', r=0)


def on_wall(name, flat, way):
    """Returns a box maker for things on a wall: (along, out, up)."""
    sideways = name in ('desk', 'side', 'wide')

    def put(a, out, z, material, r=0.003, **more):
        deep = tuple(sorted((flat + way * out[0], flat + way * out[1])))
        return box(a, deep, z, material, r, **more) if sideways else box(deep, a, z, material, r, **more)

    def spot(a, out, z):
        return (a, flat + way * out, z) if sideways else (flat + way * out, a, z)
    return put, spot


def base_board(put, spans):
    for a, b in spans:
        put((a, b), (0, 0.013), (0, 0.095), 'trim', 0.004)
        put((a, b), (0, 0.009), (0.09, 0.108), 'trim', 0.004)


def slab_door(name, flat, way, a0, a1, top, knob_at_end, rail=False):
    put, spot = on_wall(name, flat, way)
    for p, q, z0, z1 in ((a0 - 0.065, a0, 0, top), (a1, a1 + 0.065, 0, top), (a0 - 0.065, a1 + 0.065, top, top + 0.065)):
        put((p, q), (0, 0.016), (z0, z1), 'trim', 0.004)
    for p, q, z0, z1 in ((a0 - 0.064, a0 - 0.045, 0, top + 0.044), (a1 + 0.045, a1 + 0.064, 0, top + 0.044), (a0 - 0.064, a1 + 0.064, top + 0.045, top + 0.064)):
        put((p, q), (0.01, 0.024), (z0, z1), 'trim', 0.005)
    put((a0 + 0.003, a1 - 0.003), (-0.03, 0.004), (0.012, top - 0.004), 'door', 0.002)
    put((a0 + 0.001, a1 - 0.001), (-0.036, -0.032), (0.001, top - 0.001), 'black', 0)
    k = a1 - 0.07 if knob_at_end else a0 + 0.07
    out = Vector(spot(k, 1, 0.95)) - Vector(spot(k, 0, 0.95))
    lathe([(0, 0.004), (0.032, 0.004), (0.033, 0.009), (0.013, 0.014), (0.011, 0.034), (0.024, 0.042), (0.029, 0.056), (0.024, 0.069), (0, 0.073)], spot(k, 0, 0.95), 'steel', 32, out)
    hinge = a0 if knob_at_end else a1
    for z in (0.22, 1.05, top - 0.2):
        put((hinge - 0.006, hinge + 0.006), (0.0, 0.012), (z - 0.045, z + 0.045), 'brass', 0.003)
    if rail:                                         # the rack of hooks over the main door
        mid = (a0 + a1) / 2
        put((mid - 0.2, mid + 0.2), (0.016, 0.022), (top - 0.27, top - 0.262), 'black', 0.002)
        for n in range(5):
            x = mid - 0.18 + n * 0.09
            pipe([spot(x, 0.02, top - 0.2 if n in (0, 4) else top - 0.262), spot(x, 0.02, top - 0.27), spot(x, 0.03, top - 0.33), spot(x, 0.062, top - 0.325), spot(x, 0.066, top - 0.285)], 0.004, 'black')
        for x in (mid - 0.18, mid + 0.18):
            put((x - 0.008, x + 0.008), (0.004, 0.008), (top - 0.27, top + 0.0), 'black', 0.001)


def shell():
    wall_with_holes('blank', (D - 0.12, S + 0.12), B, 1, [(-1.94, -1.13, 0, 2.03), (0.62, S - 0.02, 0, H - 0.06)])
    wall_with_holes('desk', (B - 0.12, F + 0.12), D, 1, [(*DOOR[:2], 0, DOOR[2])])
    wall_with_holes('far', (D, O), F, -1, [(a, b, SILL, HEAD) for a, b in WINDOWS])
    wall_with_holes('side', (B, C), S, -1, [(2.06, 2.84, 0, 2.03)])
    wall_with_holes('step', (S, O), C, 1, [])
    wall_with_holes('wide', (C - 0.12, F + 0.12), O, -1, [])
    group('floor')
    out = [(B, D), (F, D), (F, O), (C, O), (C, S), (B, S)]
    add([(*p, 0) for p in out], [tuple(range(6))], 'carpet')
    box((B - 0.12, F + 0.12), (D - 0.12, S + 0.12), (-0.12, -0.004), 'trim', r=0)
    box((C - 0.12, F + 0.12), (S + 0.12, O + 0.12), (-0.12, -0.004), 'trim', r=0)
    group('above')
    add([(*p, H) for p in reversed(out)], [tuple(range(6))], 'ceiling')

    group('blank')
    put, spot = on_wall('blank', B, 1)
    base_board(put, [(D, -2.005), (-1.065, 0.6)])
    slab_door('blank', B, 1, -1.94, -1.13, 2.03, True, rail=True)
    put((-0.79, -0.67), (0, 0.006), (1.08, 1.2), 'plastic', 0.003)                      # light switches
    for y in (-0.757, -0.703):
        put((y - 0.005, y + 0.005), (0.004, 0.014), (1.128, 1.15), 'plastic', 0.002)
    outlet(put, -0.02, 0.36)
    # The closet: mirrors in a brass frame.
    put((0.621, S - 0.021), (-0.1, -0.05), (0.001, H - 0.061), 'black', 0)
    for y in (0.6, 1.325, S - 0.045):
        put((y, y + 0.025), (-0.02, 0.018), (0.02, H - 0.07), 'brass', 0.004)
    put((0.6, S - 0.02), (-0.03, 0.035), (H - 0.1, H - 0.045), 'brass', 0.006)
    put((0.6, S - 0.02), (-0.03, 0.02), (0, 0.022), 'brass', 0.004)

    group('side')
    put, spot = on_wall('side', S, -1)
    base_board(put, [(B, 1.995), (2.905, C)])
    slab_door('side', S, -1, 2.06, 2.84, 2.03, True)
    outlet(put, 1.2, 0.36)
    outlet(put, -0.4, 0.36)
    group('step')
    base_board(on_wall('step', C, 1)[0], [(S, O)])
    group('wide')
    base_board(on_wall('wide', O, -1)[0], [(C, F)])
    group('far')
    put, spot = on_wall('far', F, -1)
    base_board(put, [(D, O)])
    outlet(put, 1.3, 0.36)
    for a, b in WINDOWS:
        window(put, a, b)
    group('desk')
    put, spot = on_wall('desk', D, 1)
    base_board(put, [(B, DOOR[0]), (DOOR[1], F)])
    sliding_door(put)

    group('above')
    for x, y in ((0.3, 0.0), (2.35, 0.1), (4.6, 0.2), (5.2, 2.3)):
        ceiling_lamp(x, y)
    lathe([(0, 0), (0.06, 0), (0.062, -0.01), (0.05, -0.03), (0, -0.034)], (3.4, -1.1, H), 'plastic')   # smoke alarm
    box((5.3, 5.62), (-0.72, -0.52), (H - 0.008, H), 'trim', 0.003)                     # the air vent
    for n in range(9):
        box((5.33 + n * 0.031, 5.347 + n * 0.031), (-0.7, -0.54), (H - 0.014, H - 0.006), 'grey', 0.001, lean=(0, 0.6))


def outlet(put, a, z):
    put((a - 0.036, a + 0.036), (0, 0.005), (z - 0.058, z + 0.058), 'plastic', 0.003)
    for dz in (-0.025, 0.025):
        put((a - 0.016, a + 0.016), (0.003, 0.0075), (z + dz - 0.016, z + dz + 0.016), 'plastic', 0.003)
        for dx in (-0.006, 0.006):
            put((a + dx - 0.0015, a + dx + 0.0015), (0.005, 0.0079), (z + dz - 0.002, z + dz + 0.009), 'black', 0)


def window(put, a, b):
    put((a, b), (-0.1, -0.095), (SILL, HEAD), 'glass', 0)
    for p, q, z0, z1 in ((a + 0.001, a + 0.04, SILL + 0.041, HEAD - 0.041), (b - 0.04, b - 0.001, SILL + 0.041, HEAD - 0.041), (a + 0.001, b - 0.001, SILL + 0.001, SILL + 0.04), (a + 0.001, b - 0.001, HEAD - 0.04, HEAD - 0.001), ((a + b) / 2 - 0.02, (a + b) / 2 + 0.02, SILL + 0.041, HEAD - 0.041)):
        put((p, q), (-0.095, -0.055), (z0, z1), 'trim', 0.004)
    put((a + 0.001, b - 0.001), (-0.05, 0.002), (SILL + 0.0005, SILL + 0.004), 'trim', 0.001)
    put((a - 0.03, b + 0.03), (0.0005, 0.03), (SILL - 0.022, SILL + 0.003), 'trim', 0.006)
    put((a + 0.008, b - 0.008), (-0.042, 0.004), (HEAD - 0.045, HEAD - 0.002), 'blind', 0.004)
    z = HEAD - 0.06
    while z > SILL + 0.03:
        put((a + 0.012, b - 0.012), (-0.041, 0.003), (z, z + 0.0022), 'blind', 0, lean=(0, 0.95))
        z -= 0.038
    put((a + 0.01, b - 0.01), (-0.04, 0.002), (SILL + 0.004, SILL + 0.018), 'blind', 0.003)
    for x in (a + 0.22, b - 0.22):
        put((x - 0.001, x + 0.001), (0.004, 0.006), (SILL + 0.01, HEAD - 0.03), 'plastic', 0)


def sliding_door(put):
    a, b, top = DOOR
    for p, q, z0, z1 in ((a + 0.001, a + 0.05, 0.046, top - 0.051), (b - 0.05, b - 0.001, 0.046, top - 0.051), (a + 0.001, b - 0.001, top - 0.05, top - 0.001), (a + 0.001, b - 0.001, 0.001, 0.045), ((a + b) / 2 - 0.035, (a + b) / 2 + 0.035, 0.046, top - 0.051)):
        put((p, q), (-0.11, -0.05), (z0, z1), 'frame', 0.004)
    put((a - 0.07, b + 0.07), (0.0, 0.1), (top + 0.01, top + 0.1), 'slat', 0.006)
    # Upright slats, each a little curved. Two are pushed aside, which is where the sun gets in.
    r, pitch = random.Random(4), 0.083
    for n in range(int((b - a + 0.06) / pitch)):
        x = a - 0.02 + n * pitch
        if n in GAP:
            continue
        turn = 0.50 + r.uniform(-0.05, 0.05)
        wave = lambda u, v, x=x, turn=turn: (x + (u - 0.5) * 0.09 * math.cos(turn) + 0.006 * (1 - (2 * u - 1) ** 2) * math.sin(turn),
                                             D + 0.052 + (u - 0.5) * 0.09 * math.sin(turn) - 0.006 * (1 - (2 * u - 1) ** 2) * math.cos(turn), 0.02 + v * (top - 0.01))
        surface(5, 2, wave, 'slat')


GAP = (9, 10, 11)


def ceiling_lamp(x, y):
    lathe([(0, 0), (0.085, 0), (0.09, -0.012), (0.155, -0.03), (0.168, -0.042), (0.166, -0.052), (0.15, -0.056)], (x, y, H), 'nickel', 48)
    lathe([(0.152, -0.05), (0.146, -0.072), (0.122, -0.104), (0.082, -0.13), (0.036, -0.145), (0, -0.148)], (x, y, H), 'bowl', 48)
    lathe([(0.0, -0.144), (0.022, -0.146), (0.02, -0.153), (0.009, -0.158), (0.013, -0.166), (0.011, -0.176), (0.004, -0.182), (0, -0.19)], (x, y, H), 'nickel', 24)


# ---------- furniture ----------

def known(name):
    x, y, h = ROOM['furniture'][name]
    return tuple(x[i] - ROOM['flaps'] for i in (0, 1)), tuple(y), h


def desk():
    (a, b), (c, d), h = known('desk')
    c += 0.03
    top = box((a, b), (c, d), (h - 0.028, h), 'desk', 0.006)
    for x in (a + 0.16, b - 0.16):
        m = (c + d) / 2
        box((x - 0.035, x + 0.035), (m - 0.045, m + 0.045), (0.03, h - 0.05), 'black', 0.006)
        box((x - 0.028, x + 0.028), (c + 0.03, d - 0.02), (0.006, 0.034), 'black', 0.006)
        box((x - 0.03, x + 0.03), (c + 0.06, d - 0.06), (h - 0.05, h - 0.028), 'black', 0.003)
    box((a + 0.16, b - 0.16), ((c + d) / 2 - 0.03, (c + d) / 2 + 0.03), (h - 0.07, h - 0.035), 'black', 0.004)
    box((a + 0.08, b - 0.1), (c + 0.03, c + 0.27), (h + 0.1, h + 0.118), 'desk', 0.004)        # the riser
    for x in (a + 0.12, b - 0.16):
        box((x, x + 0.02), (c + 0.04, c + 0.26), (h, h + 0.1), 'black', 0.003)
    box((a + 0.42, a + 0.86), (d - 0.24, d - 0.1), (h, h + 0.018), 'black', 0.005)             # the keyboard
    for i in range(15):
        for j in range(5):
            x, y = a + 0.434 + i * 0.0279, d - 0.228 + j * 0.0235
            box((x, x + 0.0235), (y, y + 0.0195), (h + 0.016, h + 0.024), 'grey', 0.002)
    lathe([(0, 0.032), (0.018, 0.03), (0.029, 0.02), (0.031, 0.006), (0.03, 0), (0, 0)], (a + 0.98, d - 0.17, h), 'black')
    box((a + 0.9, a + 1.2), (d - 0.29, d - 0.05), (h, h + 0.003), 'black', 0.001)
    lathe([(0, 0), (0.038, 0), (0.041, 0.095), (0.037, 0.095), (0.034, 0.008), (0, 0.006)], (b - 0.2, d - 0.16, h), 'plastic')
    box((a + 0.08, a + 0.28), (d - 0.3, d - 0.02), (h, h + 0.022), 'book1', 0.002, turn=0.1)
    box((a + 0.1, a + 0.27), (d - 0.27, d - 0.04), (h + 0.022, h + 0.036), 'book3', 0.002, turn=-0.14)
    pipe([(b - 0.3, c + 0.1, h - 0.03), (b - 0.32, c + 0.08, 0.35), (b - 0.2, c + 0.1, 0.12), (b - 0.36, c + 0.16, 0.012), (b - 0.16, c + 0.28, 0.01), (b + 0.05, c + 0.06, 0.012), (b + 0.1, c + 0.02, 0.3)], 0.004, 'plastic')
    pipe([(a + 0.5, c + 0.1, h - 0.03), (a + 0.45, c + 0.1, 0.3), (a + 0.52, c + 0.14, 0.02), (a + 0.3, c + 0.2, 0.01), (a + 0.05, c + 0.1, 0.012)], 0.0035, 'black')
    box((a + 0.55, a + 0.9), (c + 0.06, c + 0.12), (0.0, 0.035), 'plastic', 0.006, turn=0.15)


def monitors():
    (a, b), (c, d), h = known('monitors')
    mid, low = (a + b) / 2, h - 0.375
    for n, (x, turn) in enumerate((((a + mid) / 2, 0.16), ((mid + b) / 2, -0.16))):
        w = mid - a - 0.012
        made_here = [box((-w / 2, w / 2), (-0.012, 0.0), (0, 0.365), 'black', 0.004),
                     box((-w / 2 + 0.06, w / 2 - 0.06), (-0.045, -0.01), (0.05, 0.31), 'black', 0.02),
                     box((-0.03, 0.03), (-0.075, -0.04), (-0.13, 0.22), 'black', 0.006)]
        s = add([(-w / 2 + 0.008, 0.0012, 0.018), (w / 2 - 0.008, 0.0012, 0.018), (w / 2 - 0.008, 0.0012, 0.357), (-w / 2 + 0.008, 0.0012, 0.357)], [(0, 1, 2, 3)], 'screen%d' % (n + 1))
        for ob in made_here + [s]:
            ob.data.transform(Matrix.Translation((x, (c + d) / 2 + 0.05, low)) @ Matrix.Rotation(turn, 4, 'Z'))
        lathe([(0, 0), (0.12, 0), (0.12, 0.008), (0, 0.012)], (x, (c + d) / 2 + 0.0, 0.818), 'black')


def chair(x, y, turn):
    here = len(made)
    for n in range(5):
        t = 2 * math.pi * n / 5 + 0.3
        e = (0.3 * math.cos(t), 0.3 * math.sin(t))
        pipe([(0.03 * math.cos(t), 0.03 * math.sin(t), 0.12), (e[0] * 0.5, e[1] * 0.5, 0.115), (e[0], e[1], 0.075)], 0.017, 'black', 12)
        side = Vector((-math.sin(t), math.cos(t), 0))
        for w in (-1, 1):
            p = Vector((*e, 0.028)) + side * 0.016 * w
            rod(p - side * 0.009, p + side * 0.009, 0.027, 'black', 20)
    rod((0, 0, 0.09), (0, 0, 0.28), 0.03, 'black', 20)
    rod((0, 0, 0.28), (0, 0, 0.42), 0.016, 'steel', 20)
    box((-0.1, 0.1), (-0.1, 0.12), (0.4, 0.44), 'black', 0.012)
    rim = lambda u: 1 - 0.11 * abs(2 * u - 1) ** 4

    def seat(u, v):
        p, q = 2 * u - 1, 2 * v - 1
        x = p * 0.255 * (1 - 0.13 * abs(q) ** 4)
        y = q * 0.245 * (1 - 0.13 * abs(p) ** 4)
        return x, y, 0.468 + 0.022 * p * p - 0.03 * max(0, q) ** 3 - 0.008 * (1 - q * q)
    finish(surface(13, 13, seat, 'cloth', 0.055), smooth=1)

    def back(u, v):
        p, q = 2 * u - 1, v
        x = p * (0.235 - 0.035 * q ** 3) * (1 - 0.1 * abs(2 * q - 1) ** 5)
        return x, -0.255 - 0.1 * q + 0.06 * p * p + 0.03 * math.sin(q * math.pi), 0.56 + 0.43 * q - 0.03 * p ** 4 * (1 if q > 0.5 else -1)
    finish(surface(13, 13, back, 'cloth', 0.034), smooth=1)
    pipe([(0, -0.05, 0.42), (0, -0.2, 0.43), (0, -0.275, 0.5), (0, -0.305, 0.72)], 0.02, 'black', 12)
    for s in (-1, 1):
        pipe([(s * 0.2, -0.02, 0.45), (s * 0.3, -0.02, 0.45), (s * 0.325, 0.0, 0.55), (s * 0.325, 0.02, 0.66), (s * 0.315, -0.06, 0.685), (s * 0.3, -0.2, 0.68), (s * 0.235, -0.31, 0.69)], 0.016, 'black', 12)
        box((s * 0.318 - 0.027, s * 0.318 + 0.027), (-0.15, 0.1), (0.675, 0.7), 'black', 0.012)
    for ob in made[here:]:
        ob.data.transform(Matrix.Translation((x, y, 0)) @ Matrix.Rotation(turn, 4, 'Z'))


def cooler():
    (a, b), (c, d), h = known('cooler')
    d -= 0.02
    box((a, b), (c, d), (0.07, h), 'plastic', 0.035)
    box((a + 0.045, b - 0.045), (c - 0.004, c + 0.02), (0.5, 0.8), 'black', 0.012)
    for n in range(8):
        z = 0.53 + n * 0.033
        box((a + 0.055, b - 0.055), (c - 0.014, c + 0.006), (z, z + 0.006), 'plastic', 0.002, lean=(0.5, 0))
    box((a + 0.05, b - 0.05), (c - 0.003, c + 0.02), (0.14, 0.44), 'plastic', 0.01)
    box((a + 0.08, b - 0.08), (c + 0.04, d - 0.06), (h - 0.006, h + 0.006), 'grey', 0.004)
    for x in (a + 0.1, a + 0.21, a + 0.32):
        rod((x, c - 0.016, 0.845), (x, c + 0.004, 0.845), 0.014, 'grey', 20)
    for x in (a + 0.05, b - 0.05):
        for y in (c + 0.05, d - 0.05):
            rod((x - 0.011, y, 0.027), (x + 0.011, y, 0.027), 0.027, 'black', 18)
            rod((x, y, 0.03), (x, y, 0.08), 0.008, 'black', 10)
    pipe([(a - 0.004, c + 0.2, 0.62), (a - 0.03, c + 0.18, 0.4), (a - 0.05, c + 0.1, 0.1), (a - 0.14, c + 0.02, 0.008), (a - 0.3, c + 0.16, 0.008), (a - 0.36, d + 0.0, 0.05)], 0.0045, 'black')


def bed():
    (a, b), (c, d), h = known('bed')
    # Side rails with drawers, a low foot rail and the sleigh headboard.
    for x0, x1, way in ((a, a + 0.05, -1), (b - 0.05, b, 1)):
        box((x0, x1), (c + 0.03, d), (0.07, 0.4), 'cherry', 0.008, grain=1)
        edge = x0 if way < 0 else x1
        for n in range(2):
            y0 = c + 0.2 + n * 0.95
            box((min(edge, edge + way * 0.014), max(edge, edge + way * 0.014)), (y0, y0 + 0.88), (0.12, 0.34), 'cherry', 0.01, grain=1)
            for y in (y0 + 0.25, y0 + 0.63):
                lathe([(0, 0), (0.007, 0), (0.006, 0.014), (0.014, 0.02), (0.013, 0.028), (0, 0.031)], (edge + way * 0.014, y, 0.235), 'brass', 18, (way, 0, 0))
        box((x0 - 0.008 * (way < 0), x1 + 0.008 * (way > 0)), (c, d), (0.395, 0.425), 'cherry', 0.01, grain=1)
    box((a - 0.01, b + 0.01), (c, c + 0.07), (0.05, 0.47), 'cherry', 0.01, grain=0)
    box((a - 0.02, b + 0.02), (c - 0.015, c + 0.085), (0.465, 0.505), 'cherry', 0.014, grain=0)
    for n in range(2):
        w = (b - a) / 2
        box((a + n * w + 0.1, a + (n + 1) * w - 0.06), (c - 0.008, c + 0.02), (0.13, 0.4), 'cherry', 0.012, grain=0)
    for x in (a, b - 0.09):
        box((x, x + 0.09), (c - 0.01, c + 0.09), (0, 0.5), 'cherry', 0.012, grain=2)
    (a2, b2), (c2, d2), h2 = known('headboard')
    d2 = O - 0.03
    line = [(-0.10, 0.0), (-0.10, 0.35), (-0.105, 0.6), (-0.085, 0.82), (-0.045, 1.02), (0.0, 1.17), (0.035, 1.27), (0.05, 1.33)]
    line = [(d2 - 0.12 + y, z * h2 / 1.4) for y, z in line]
    curve = lambda u, v: (a2 - 0.02 + u * (b2 - a2 + 0.04), np.interp(v, np.linspace(0, 1, 8), [p[0] for p in line]), np.interp(v, np.linspace(0, 1, 8), [p[1] for p in line]))
    ob = surface(3, 15, curve, 'cherry', 0.045, smooth=1)
    ob['grain'] = 0
    for n in range(2):
        w = (b2 - a2) / 2
        for inset, out in ((0.1, 0.046), (0.17, 0.06)):
            panel = lambda u, v, n=n, inset=inset, out=out: (a2 + n * w + inset + u * (w - 2 * inset), curve(0, 0.47 + inset * 0.45 + v * (0.43 - inset * 0.9))[1] - out, curve(0, 0.47 + inset * 0.45 + v * (0.43 - inset * 0.9))[2])
            ob = surface(3, 17, panel, 'cherry', 0.03)
            ob['grain'] = 0
            finish(ob, 0.004)
    rod((a2 - 0.03, d2 - 0.06, h2 - 0.065), (b2 + 0.03, d2 - 0.06, h2 - 0.065), 0.058, 'cherry', 32)['grain'] = 0
    for x in (a2 - 0.03, b2 + 0.03):
        rod((x - 0.008, d2 - 0.06, h2 - 0.065), (x + 0.008, d2 - 0.06, h2 - 0.065), 0.066, 'cherry', 32)

    def quilted(u, v):                               # the mattress in its sheet, with a few soft waves
        p, q = 2 * u - 1, 2 * v - 1
        drop = max(abs(p), abs(q)) ** 16
        z = h - 0.005 + 0.012 * math.sin(5.1 * u + 2.2 * v) * math.sin(4.3 * v) + 0.005 * math.sin(23 * u + 9 * v) * math.cos(17 * v)
        return a + 0.06 + u * (b - a - 0.12), c + 0.09 + v * (d2 - 0.17 - c - 0.09), z - 0.05 * drop
    surface(60, 60, quilted, 'sheet')
    box((a + 0.055, b - 0.055), (c + 0.085, d2 - 0.16), (0.3, h - 0.02), 'sheet', 0.05)
    for n, (x, tone) in enumerate(((a + 0.52, 'sheet'), (b - 0.5, 'pillow'))):
        pillow(x, d2 - 0.42, h, tone, 0.05 - 0.14 * n)
    blanket(a, b, c, d, h)


def pillow(x, y, z, material, turn):
    def puff(side):
        def at(u, v):
            p, q = 2 * u - 1, 2 * v - 1
            fat = max(0.0, (1 - p ** 4) * (1 - q ** 4)) ** 0.55
            crease = 0.008 * math.sin(9 * p + 4 * q) * fat + 0.006 * math.sin(14 * q - 5 * p)
            pull = 1 - 0.07 * (1 - abs(p)) * abs(q) ** 2 - 0.07 * (1 - abs(q)) * abs(p) ** 2
            return p * 0.36 * pull, q * 0.24 * pull, (0.085 * fat + crease * fat) * side
        return at
    for side in (1, -1):
        ob = surface(36, 28, puff(side), material)
        ob.data.transform(Matrix.Translation((x, y, z + 0.085)) @ Matrix.Rotation(turn, 4, 'Z') @ Matrix.Rotation(0.2, 4, 'X'))


def blanket(a, b, c, d, h):
    """A thrown blanket. Blender's cloth simulation drops it on the bed, so the folds are real ones."""
    n, wide, long = 92, 2.1, 1.8
    keep = Path(tempfile.gettempdir()) / 'sentinel-blanket.npy'        # it takes minutes, so once is enough
    if keep.exists():
        return lay(np.load(keep), n)
    r = random.Random(12)
    waves = [(r.uniform(-9, 9), r.uniform(-9, 9), r.uniform(0, 6.3), r.uniform(0.02, 0.06)) for _ in range(9)]
    x0, y0 = (a + b) / 2 - 0.25, c + 0.62

    def start(u, v):
        p, q = u - 0.5, v - 0.5
        z = h + 0.3 + sum(k * math.sin(i * u * 2 + j * v * 2 + t) for i, j, t, k in waves)
        squeeze = 0.72 + 0.08 * math.sin(5 * v)       # bunched up, so there's spare cloth to fold
        t = 0.3
        px, py = p * wide * squeeze, q * long * 0.66
        return x0 + px * math.cos(t) - py * math.sin(t), y0 + px * math.sin(t) + py * math.cos(t), z + 0.10 * math.sin(26 * u + 5 * v) + 0.05 * math.sin(31 * v)
    ob = surface(n, n, start, 'fleece')
    rest = np.array([(u * wide, v * long, 0) for v in np.linspace(0, 1, n) for u in np.linspace(0, 1, n)])
    ob.shape_key_add(name='Basis')
    flat = ob.shape_key_add(name='flat')
    for k, p in enumerate(rest):
        flat.data[k].co = p
    flat.value = 0
    hard = []
    for x, y, z in (((a + 0.06, b - 0.06), (c + 0.09, d), (0.1, h)), ((a - 0.02, b + 0.02), (c - 0.015, c + 0.085), (0.0, 0.505)),
                    ((a - 0.012, a + 0.06), (c, d), (0.0, 0.42)), ((-9, 9), (-9, 9), (-0.5, 0.0))):
        m = box(x, y, z, 'black', 0)
        made.remove(m)
        m.modifiers.new('c', 'COLLISION')
        m.collision.thickness_outer, m.collision.cloth_friction = 0.012, 25
        hard.append(m)
    cloth = ob.modifiers.new('cloth', 'CLOTH')
    s = cloth.settings
    s.quality, s.mass, s.air_damping = 5, 0.35, 2.5
    s.tension_stiffness = s.compression_stiffness = 9
    s.shear_stiffness, s.bending_stiffness = 2.5, 0.12
    s.rest_shape_key = flat
    k = cloth.collision_settings
    k.use_self_collision, k.self_distance_min, k.distance_min, k.collision_quality = True, 0.012, 0.012, 2
    scene = bpy.context.scene
    cloth.point_cache.frame_start, cloth.point_cache.frame_end = 1, 64
    for frame in range(1, 65):
        scene.frame_set(frame)
    done = bpy.data.meshes.new_from_object(ob.evaluated_get(bpy.context.evaluated_depsgraph_get()))
    v = [tuple(p.co) for p in done.vertices]
    for m in hard:
        bpy.data.objects.remove(m)
    made.remove(ob)
    bpy.data.objects.remove(ob)
    scene.frame_set(1)
    if not np.isfinite(v).all() or max(p[2] for p in v) > h + 0.6:
        raise SystemExit('the blanket went wild, change its numbers')
    np.save(keep, v)
    lay(v, n)


def lay(v, n):
    f = [(j * n + i, j * n + i + 1, (j + 1) * n + i + 1, (j + 1) * n + i) for j in range(n - 1) for i in range(n - 1)]
    ob = add(v, f, 'fleece', True, weld=False)
    ob['cloth'] = n
    m = ob.modifiers.new('t', 'SOLIDIFY')
    m.thickness, m.offset = 0.014, 0


def dresser():
    (a, b), (c, d), h = known('dresser')
    b -= 0.02
    box((a + 0.02, b), (c, d), (0.03, h - 0.025), 'plastic', 0.003)
    box((a, b), (c - 0.01, d + 0.01), (h - 0.025, h), 'plastic', 0.004)
    for n in range(4):
        z = 0.05 + n * 0.186
        for y0, y1 in (((c + 0.006, d - 0.006),) if n < 3 else ((c + 0.006, (c + d) / 2 - 0.003), ((c + d) / 2 + 0.003, d - 0.006))):
            box((a + 0.002, a + 0.022), (y0, y1), (z, z + 0.18), 'plastic', 0.003)
            lathe([(0, 0), (0.007, 0), (0.006, 0.012), (0.015, 0.018), (0.014, 0.025), (0, 0.027)], (a + 0.002, (y0 + y1) / 2, z + 0.1), 'steel', 18, (-1, 0, 0))
    x, y, z = a + 0.1, c + 0.14, h                   # the printer
    box((x, x + 0.4), (y, y + 0.44), (z, z + 0.14), 'black', 0.012)
    box((x - 0.01, x + 0.4), (y - 0.006, y + 0.446), (z + 0.05, z + 0.16), 'plastic', 0.012)
    box((x + 0.02, x + 0.4), (y + 0.01, y + 0.43), (z + 0.16, z + 0.205), 'plastic', 0.014)
    box((x + 0.05, x + 0.36), (y + 0.04, y + 0.4), (z + 0.204, z + 0.209), 'grey', 0.002)
    box((x - 0.012, x + 0.02), (y + 0.1, y + 0.34), (z + 0.055, z + 0.085), 'black', 0.003)
    box((x - 0.013, x), (y + 0.3, y + 0.42), (z + 0.115, z + 0.15), 'black', 0.003, lean=(0, 0.3))


def tv_unit():
    (a, b), (c, d), h = known('bookshelf')
    c = max(c, D + 0.03)
    split = a + 0.62 * (b - a)
    for x in (a, split, b - 0.025):
        box((x, x + 0.025), (c, d), (0, h - 0.03), 'oak', 0.003, grain=2)
    box((a - 0.02, b + 0.02), (c - 0.01, d + 0.02), (h - 0.035, h), 'oak', 0.008)
    box((a, b), (c, d - 0.01), (0.05, 0.075), 'oak', 0.003)
    box((a, b), (c, c + 0.008), (0.05, h - 0.03), 'oak', 0, grain=0)
    for x0, x1, zs in ((a, split, (0.42, 0.8)), (split, b, (0.36, 0.66, 0.95))):
        for z in zs:
            box((x0 + 0.02, x1), (c, d - 0.01), (z, z + 0.022), 'oak', 0.003)
    box((a + 0.03, split - 0.003), (d - 0.02, d - 0.002), (0.08, 0.415), 'oak', 0.006, grain=0)
    r = random.Random(3)
    x = split + 0.04
    for n in range(8):
        w, t = r.uniform(0.018, 0.04), r.uniform(0.18, 0.25)
        box((x, x + w), (c + 0.04, c + 0.22), (0.682, 0.682 + t), 'book%d' % r.randint(1, 3), 0.002)
        x += w + 0.002
    for n in range(4):
        box((split + 0.06, split + 0.3), (c + 0.1, c + 0.34), (0.382 + n * 0.02, 0.4 + n * 0.02), 'book%d' % (n % 3 + 1), 0.002, turn=r.uniform(-0.1, 0.1))
    # A sports bag on the open shelf
    mid = (a + split) / 2
    lathe([(0, -0.3), (0.06, -0.3), (0.105, -0.27), (0.125, -0.2), (0.13, 0), (0.125, 0.2), (0.105, 0.27), (0.06, 0.3), (0, 0.3)], (mid, (c + d) / 2 + 0.02, 0.572), 'bag', 32, (1, 0, 0))
    pipe([(mid - 0.14, d - 0.1, 0.6), (mid - 0.12, d + 0.0, 0.72), (mid + 0.02, d + 0.02, 0.74), (mid + 0.13, d - 0.01, 0.71), (mid + 0.14, d - 0.1, 0.6)], 0.01, 'black')
    # The low oak table beside it
    x0, x1, y0, y1 = a - 0.25, a + 0.6, d + 0.1, d + 0.66
    box((x0, x1), (y0, y1), (0.405, 0.445), 'oak', 0.012)
    box((x0 + 0.05, x1 - 0.05), (y0 + 0.05, y1 - 0.05), (0.33, 0.405), 'oak', 0.004)
    for x in (x0 + 0.02, x1 - 0.1):
        for y in (y0 + 0.02, y1 - 0.1):
            box((x, x + 0.08), (y, y + 0.08), (0, 0.405), 'oak', 0.01, grain=2)
    lathe([(0, 0), (0.1, 0), (0.1, 1.15), (0.078, 1.15), (0.078, 1.12), (0, 1.12)], (b + 0.2, c + 0.13, 0), 'rug', 32)     # a rolled-up rug


def treadmill():
    (a, b), (c, d), h = known('treadmill')
    box((a, b), (c, d), (0.045, h - 0.035), 'black', 0.012)
    box((a + 0.14, b - 0.02), (c + 0.055, d - 0.055), (h - 0.04, h - 0.022), 'belt', 0.006)
    for y0, y1 in ((c, c + 0.055), (d - 0.055, d)):
        box((a + 0.12, b), (y0, y1), (h - 0.045, h - 0.012), 'grey', 0.006)
    box((a, a + 0.15), (c, d), (0.05, h + 0.012), 'black', 0.022)
    rod((b - 0.005, c + 0.02, 0.075), (b - 0.005, d - 0.02, 0.075), 0.035, 'black', 20)
    for x in (a + 0.06, b - 0.1):
        for y in (c + 0.04, d - 0.04):
            rod((x, y, 0), (x, y, 0.05), 0.02, 'black', 14)


LAMP = (1.42, -1.42)                                 # where the floor lamp stands, a guess
GLOBES = [(0.19, 0.05, 1.34, (0.75, 0.15, 0.4)), (-0.17, 0.1, 1.13, (-0.7, 0.45, 0.35))]


def floor_lamp():
    x, y = LAMP
    lathe([(0, 0), (0.145, 0), (0.147, 0.008), (0.13, 0.018), (0.03, 0.026), (0.016, 0.05), (0, 0.05)], (x, y, 0), 'steel', 48)
    rod((x, y, 0.02), (x, y, 1.5), 0.0105, 'steel', 20)
    ball((x, y, 1.505), 0.014, 'steel')
    for dx, dy, z, way in GLOBES:
        rod((x - dx * 0.25, y - dy * 0.25, z + 0.05), (x + dx * 0.7, y + dy * 0.7, z + 0.02), 0.0055, 'steel')
        rod((x, y, z + 0.018), (x, y, z + 0.07), 0.019, 'steel', 20)
        r = 0.115                                    # a white glass ball, cut open on one side
        profile = [(r * math.sin(t), -r * math.cos(t)) for t in np.linspace(0, 2.15, 18)]
        profile += [(p * 0.95, q * 0.95) for p, q in profile[::-1]]
        lathe(profile, (x + dx, y + dy, z), 'globe', 40, way)
    pipe([(x + 0.19, y + 0.05, 1.25), (x + 0.16, y + 0.03, 0.9), (x + 0.05, y + 0.02, 0.5), (x + 0.1, y - 0.02, 0.1), (x + 0.25, y - 0.1, 0.008), (x + 0.42, y - 0.3, 0.008), (x + 0.5, D + 0.03, 0.02)], 0.003, 'plastic')


def small_things():
    # An open cardboard box near the side door, away from both X's
    x, y, w, l, h = 1.55, 1.8, 0.17, 0.13, 0.22
    for ox, oy, sx, sy in ((-w, 0, 0.004, l), (w, 0, 0.004, l), (0, -l, w, 0.004), (0, l, w, 0.004)):
        box((x + ox - sx, x + ox + sx), (y + oy - sy, y + oy + sy), (0, h), 'board', 0)
    box((x - w, x + w), (y - l, y + l), (0.002, 0.008), 'board', 0)
    for ox, oy, way in ((-w, 0, (0, -2.3)), (w, 0, (0, 2.1)), (0, -l, (2.2, 0)), (0, l, (-2.4, 0))):
        flap = box((-w if ox == 0 else -0.002, w if ox == 0 else 0.002), (-l if oy == 0 else -0.002, l if oy == 0 else 0.002), (0, 0.12), 'board', 0)
        flap.data.transform(Matrix.Translation((x + ox, y + oy, h)) @ Matrix.Rotation(way[0] * 0.42, 4, 'X') @ Matrix.Rotation(way[1] * 0.42, 4, 'Y'))


def stations():
    for s in ROOM['stations']:
        here = len(made)
        box((-0.037, 0.037), (-0.037, 0.037), (-0.032, 0.03), 'black', 0.01)
        box((-0.031, 0.031), (-0.031, 0.031), (0.027, 0.0325), 'face', 0.002)
        ball((0.021, -0.027, 0.033), 0.0028, 'led')
        way = Vector(s['aim'])
        turn = way.to_track_quat('Z', 'Y').to_matrix().to_4x4()
        for ob in made[here:]:
            ob.data.transform(Matrix.Translation(s['at']) @ turn)
        x, y, z = s['at']
        wall_y = S if y > 0 else D
        rod((x, y, z), (x, wall_y - 0.01 * (1 if y > 0 else -1), z - 0.01), 0.011, 'black', 16)
        on_wall('side' if y > 0 else 'desk', wall_y, -1 if y > 0 else 1)[0]((x - 0.03, x + 0.03), (0, 0.008), (z - 0.05, z + 0.03), 'black', 0.004)


def build():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    shell()
    group('')
    for thing in (desk, monitors, cooler, bed, dresser, tv_unit, treadmill, floor_lamp, small_things, stations):
        thing()
    chair(2.42, -0.98, math.pi + 0.5)


# ---------- light ----------

def srgb(c):
    v = np.array([int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)])
    return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)


def paint_for_light(drawn):
    """Plain materials for working out the light: the average color is all that bounces."""
    for name, m in MATERIALS.items():
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        nodes, links = mat.node_tree.nodes, mat.node_tree.links
        nodes.clear()
        if 'pattern' in m:
            a = np.asarray(drawn[m['pattern']], float) / 255
            color = (a ** 2.2).reshape(-1, 3).mean(0)
        else:
            color = srgb(m['color']) * (0.55 if m.get('metal') else 1)
        out, diffuse = nodes.new('ShaderNodeOutputMaterial'), nodes.new('ShaderNodeBsdfDiffuse')
        diffuse.inputs[0].default_value = (*color, 1)
        last = diffuse
        if name in ('slat', 'blind'):                # some light comes through a blind
            through, mix = nodes.new('ShaderNodeBsdfTranslucent'), nodes.new('ShaderNodeMixShader')
            through.inputs[0].default_value = (0.9, 0.86, 0.78, 1)
            mix.inputs[0].default_value = 0.3
            links.new(diffuse.outputs[0], mix.inputs[1])
            links.new(through.outputs[0], mix.inputs[2])
            last = mix
        links.new(last.outputs[0], out.inputs[0])
        target = nodes.new('ShaderNodeTexImage')
        target.name = 'target'
        nodes.active = target


def lamp(kind, name, power, color, **more):
    data = bpy.data.lights.new(name, kind)
    data.energy, data.color = power, color
    ob = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(ob)
    for k, v in more.items():
        setattr(data if hasattr(data, k) else ob, k, v)
    return ob


def lights(when):
    for ob in [o for o in bpy.data.objects if o.type == 'LIGHT']:
        bpy.data.objects.remove(ob)
    world = bpy.data.worlds.get('w') or bpy.data.worlds.new('w')
    bpy.context.scene.world = world
    world.use_nodes = True
    sky = world.node_tree.nodes['Background']
    if when == 'day':
        sky.inputs[0].default_value, sky.inputs[1].default_value = (0.62, 0.77, 1.0, 1), 1.0
        sun = lamp('SUN', 'sun', 26, (1.0, 0.83, 0.62), angle=math.radians(0.6))
        sun.rotation_euler = SUN.to_track_quat('-Z', 'Y').to_euler()
        # The glow of the blinds. Placed on the room's side of them, so the light finds its way in.
        a, b, top = DOOR
        o = lamp('AREA', 'door', 62, (1.0, 0.95, 0.88), shape='RECTANGLE', size=b - a, size_y=top - 0.1, location=((a + b) / 2, D + 0.13, top / 2))
        o.rotation_euler = Vector((0, 1, 0)).to_track_quat('-Z', 'Z').to_euler()
        for p, q in WINDOWS:
            o = lamp('AREA', 'window', 30, (0.93, 0.96, 1.0), shape='RECTANGLE', size=q - p, size_y=HEAD - SILL, location=(F - 0.03, (p + q) / 2, (SILL + HEAD) / 2))
            o.rotation_euler = Vector((-1, 0, -0.12)).to_track_quat('-Z', 'Z').to_euler()
    else:
        sky.inputs[1].default_value = 0
        x, y = LAMP
        for dx, dy, z, way in GLOBES:
            lamp('POINT', 'globe', 26, (1.0, 0.62, 0.32), shadow_soft_size=0.1, location=(x + dx, y + dy, z))
        for x, y, power in ((0.3, 0.0, 5), (2.35, 0.1, 5), (4.6, 0.2, 13), (5.2, 2.3, 13)):
            lamp('POINT', 'bowl', power, (1.0, 0.66, 0.38), shadow_soft_size=0.13, location=(x, y, H - 0.2))
        (a, b), (c, d), h = known('monitors')
        for k, turn in ((0.25, 0.16), (0.75, -0.16)):
            o = lamp('AREA', 'screen', 7, (0.3, 0.45, 1.0), shape='RECTANGLE', size=(b - a) / 2 - 0.05, size_y=0.33, location=(a + k * (b - a), (c + d) / 2 + 0.065, h - 0.19))
            o.rotation_euler = (Matrix.Rotation(turn, 3, 'Z') @ Vector((0, 1, 0))).to_track_quat('-Z', 'Z').to_euler()


def join(atlas):
    """One mesh for each light map, with the shapes as they look in the end."""
    deps = bpy.context.evaluated_depsgraph_get()
    done = []
    for ob in [o for o in made if o['atlas'] == atlas]:
        mesh = bpy.data.meshes.new_from_object(ob.evaluated_get(deps))
        if not len(mesh.polygons):
            continue
        add_pattern_uv(mesh, ob)
        mesh.materials.clear()
        mesh.materials.append(bpy.data.materials[ob['material']])
        tag = mesh.attributes.new('group', 'INT', 'FACE')
        tag.data.foreach_set('value', [GROUPS.index(ob['group'])] * len(mesh.polygons))
        o = bpy.data.objects.new('part', mesh)
        bpy.context.collection.objects.link(o)
        done.append(o)
    bpy.ops.object.select_all(action='DESELECT')
    for o in done:
        o.select_set(True)
    bpy.context.view_layer.objects.active = done[0]
    bpy.ops.object.join()
    whole = bpy.context.view_layer.objects.active
    whole.name = atlas
    return whole


GROUPS = ['', 'floor', 'above', 'blank', 'desk', 'far', 'side', 'step', 'wide']


def add_pattern_uv(mesh, ob):
    """Where each pattern goes, in meters, so its size is the same on everything."""
    for layer in list(mesh.uv_layers):
        mesh.uv_layers.remove(layer)
    size = MATERIALS[ob['material']].get('size', 1.0)
    n = len(mesh.loops)
    spots = np.empty(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get('co', spots)
    spots = spots.reshape(-1, 3)
    corner = np.empty(n, int)
    mesh.loops.foreach_get('vertex_index', corner)
    uv = np.zeros((n, 2))
    grain = ob['grain']
    offset = (hash((round(spots[:, 0].min(), 3), round(spots[:, 1].min(), 3))) % 97) / 97 if 'pattern' in MATERIALS[ob['material']] else 0
    for p in mesh.polygons:
        k = int(np.argmax(np.abs(p.normal)))
        across = [i for i in range(3) if i != k]
        if grain in across:
            across.sort(key=lambda i: i != grain)
        i = list(p.loop_indices)
        uv[i] = spots[corner[i]][:, across]
    if ob['material'] not in ('carpet', 'ceiling', 'wall'):
        uv += offset
    if 'cloth' in ob:                                # a blanket's pattern follows the cloth, not the room
        uv = spots[corner][:, :2] * 1.0
    if ob['material'].startswith('screen'):
        low, high = spots.min(0), spots.max(0)
        uv = np.stack([1 - (spots[corner][:, 0] - low[0]) / (high[0] - low[0]), (spots[corner][:, 2] - low[2]) / (high[2] - low[2])], -1)
        size = 1.0
    mesh.uv_layers.new(name='pattern').data.foreach_set('uv', (uv / size).ravel())


def unfold(ob):
    """Lays every face flat on the light map."""
    mesh = ob.data
    light = mesh.uv_layers.new(name='light')
    mesh.uv_layers.active = light
    bpy.ops.object.select_all(action='DESELECT')
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=0.0, area_weight=0.0, correct_aspect=False, scale_to_bounds=False)
    bpy.ops.object.mode_set(mode='OBJECT')
    # Same size for everything, except that the floor gets more: it's close, and the sun falls on it.
    n = len(mesh.loops)
    uv, light = np.empty(n * 2), mesh.uv_layers['light']     # found again: editing moves it
    light.data.foreach_get('uv', uv)
    uv = uv.reshape(-1, 2)
    names = [m.name for m in mesh.materials]
    grow = {'carpet': 1.9, 'ceiling': 0.8, 'fleece': 1.0}
    side = np.empty(len(mesh.polygons), int)
    mesh.attributes['group'].data.foreach_get('value', side)
    inward = {'blank': (1, 0), 'desk': (0, 1), 'far': (-1, 0), 'side': (0, -1), 'step': (1, 0), 'wide': (0, -1)}
    for p in mesh.polygons:
        name, part = names[p.material_index], GROUPS[side[p.index]]
        k = grow.get(name, 1.0)
        # Hardly anyone looks at the walls from outside, or at the slab under the floor.
        if (part in inward and name == 'wall' and p.normal.x * inward[part][0] + p.normal.y * inward[part][1] < 0.5) or (part == 'floor' and name == 'trim') or name == 'glass':
            k = 0.12
        if k != 1:
            i = list(p.loop_indices)
            uv[i] *= k
    light.data.foreach_set('uv', uv.ravel())
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    bpy.ops.uv.select_all(action='SELECT')
    bpy.ops.uv.pack_islands(rotate=True, scale=True, margin_method='FRACTION', margin=0.0016, shape_method='AABB')
    bpy.ops.object.mode_set(mode='OBJECT')


def bake(ob, size, samples):
    """The light that reaches every spot, without the color of the thing itself."""
    image = bpy.data.images.new('bake', size, size, float_buffer=True, alpha=True)
    image.generated_color = (0, 0, 0, 0)
    for m in ob.data.materials:
        m.node_tree.nodes['target'].image = image
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    scene.cycles.device, scene.cycles.samples = 'CPU', samples
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.max_bounces, scene.cycles.diffuse_bounces = 8, 7
    scene.cycles.sample_clamp_indirect = 6
    scene.render.bake.margin = 6
    scene.render.bake.margin_type = 'EXTEND'
    bpy.ops.object.select_all(action='DESELECT')
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    bpy.ops.object.bake(type='DIFFUSE', pass_filter={'DIRECT', 'INDIRECT'}, use_clear=True, margin=6)
    a = np.empty(size * size * 4, np.float32)
    image.pixels.foreach_get(a)
    bpy.data.images.remove(image)
    return a.reshape(size, size, 4)[..., :3]


def clean(a):
    """Takes the grain out with the same tool Blender uses for its pictures."""
    size = a.shape[0]
    image = bpy.data.images.new('noisy', size, size, float_buffer=True)
    image.colorspace_settings.name = 'Non-Color'
    image.pixels.foreach_set(np.concatenate([a, np.ones((size, size, 1), np.float32)], -1).ravel())
    scene = bpy.data.scenes.new('clean')
    tree = bpy.data.node_groups.new('clean', 'CompositorNodeTree')
    scene.compositing_node_group, scene.render.compositor_device = tree, 'CPU'
    tree.interface.new_socket('Image', in_out='OUTPUT', socket_type='NodeSocketColor')
    source, tool, out = tree.nodes.new('CompositorNodeImage'), tree.nodes.new('CompositorNodeDenoise'), tree.nodes.new('NodeGroupOutput')
    source.image = image
    tree.links.new(source.outputs[0], tool.inputs[0])
    tree.links.new(tool.outputs[0], out.inputs[0])
    scene.render.resolution_x = scene.render.resolution_y = size
    scene.render.resolution_percentage = 100
    scene.view_settings.view_transform = 'Raw'
    scene.render.image_settings.file_format, scene.render.image_settings.color_depth = 'OPEN_EXR', '32'
    path = '/tmp/room-clean.exr'
    scene.render.filepath = path
    scene.camera = bpy.data.objects.new('c', bpy.data.cameras.new('c'))
    scene.collection.objects.link(scene.camera)
    bpy.ops.render.render(write_still=True, scene=scene.name)
    back = bpy.data.images.load(path, check_existing=False)
    back.colorspace_settings.name = 'Non-Color'
    b = np.empty(size * size * 4, np.float32)
    back.pixels.foreach_get(b)
    bpy.data.images.remove(back)
    bpy.data.images.remove(image)
    bpy.data.scenes.remove(scene)
    return np.maximum(b.reshape(size, size, 4)[..., :3], 0)


# ---------- writing it down ----------

def pack(array):
    return base64.b64encode(array.tobytes()).decode()


def parts(ob, atlas):
    """One piece for each material and group, with whole numbers so the file stays small."""
    mesh = ob.data
    mesh.calc_loop_triangles()
    n = len(mesh.loops)
    spots, normals = np.empty(len(mesh.vertices) * 3), np.empty(n * 3)
    mesh.vertices.foreach_get('co', spots)
    mesh.corner_normals.foreach_get('vector', normals)
    corner = np.empty(n, int)
    mesh.loops.foreach_get('vertex_index', corner)
    uvs = []
    for name in ('pattern', 'light'):
        uv = np.empty(n * 2)
        mesh.uv_layers[name].data.foreach_get('uv', uv)
        uvs.append(uv.reshape(-1, 2))
    p, q = spots.reshape(-1, 3)[corner], normals.reshape(-1, 3)
    p, q = p[:, [0, 2, 1]] * (1, 1, -1), q[:, [0, 2, 1]] * (1, 1, -1)      # three.js has y up
    tri = np.empty(len(mesh.loop_triangles) * 3, int)
    mesh.loop_triangles.foreach_get('loops', tri)
    face = np.empty(len(mesh.loop_triangles), int)
    mesh.loop_triangles.foreach_get('polygon_index', face)
    material, group_ = np.empty(len(mesh.polygons), int), np.empty(len(mesh.polygons), int)
    mesh.polygons.foreach_get('material_index', material)
    mesh.attributes['group'].data.foreach_get('value', group_)
    found = []
    for m in np.unique(material):
        for g in np.unique(group_):
            pick = tri.reshape(-1, 3)[(material[face] == m) & (group_[face] == g)].ravel()
            if not len(pick):
                continue
            low, span = p[pick].min(0), max(np.ptp(p[pick], axis=0).max(), 1e-6)
            u0 = uvs[0][pick]
            u0 = u0 - np.floor(u0.min(0))
            far = max(u0.max(), 1e-6)
            q[np.abs(q).sum(1) < 0.1] = (0, 1, 0)        # a face with no size has no direction
            table = np.concatenate([np.round((p[pick] - low) / span * 65535), np.round(q[pick] * 127), np.round(u0 / far * 65535), np.round(uvs[1][pick] * 65535)], 1).astype(int)
            rows, index = np.unique(table, axis=0, return_inverse=True)
            found.append({
                'material': mesh.materials[m].name, 'group': GROUPS[g], 'atlas': atlas, 'low': np.round(low, 5).tolist(), 'span': round(float(span), 6), 'far': round(float(far), 5),
                'count': len(rows), 'spots': pack(rows[:, :3].astype(np.uint16)), 'normals': pack(rows[:, 3:6].astype(np.int8)), 'pattern': pack(rows[:, 6:8].astype(np.uint16)),
                'light': pack(rows[:, 8:10].astype(np.uint16)), 'index': pack(index.astype(np.uint16 if len(rows) < 65536 else np.uint32)), 'wide': len(rows) >= 65536})
    return found


def picture_of(path, drawn):
    """Not used by the app: shows the shapes the way Blender sees them."""
    lights('day')
    for name, m in MATERIALS.items():
        if 'pattern' in m:
            nodes, links = bpy.data.materials[name].node_tree.nodes, bpy.data.materials[name].node_tree.links
            t = nodes.new('ShaderNodeTexImage')
            t.image = bpy.data.images.load(str(OUT / (m['pattern'] + '.webp')))
            links.new(t.outputs[0], next(x for x in nodes if x.type == 'BSDF_DIFFUSE').inputs[0])
    for ob in bpy.data.objects:
        if ob.type == 'MESH':
            ob.data.uv_layers.active = ob.data.uv_layers['pattern']
            ob.data.uv_layers['pattern'].active_render = True
    scene = bpy.context.scene
    scene.render.engine, scene.cycles.samples, scene.cycles.use_denoising = 'CYCLES', 48, True
    scene.render.resolution_x, scene.render.resolution_y = 1000, 640
    scene.view_settings.view_transform = 'AgX'
    for n, (eye, to) in enumerate((((-1.5, -1.5, 1.6), (1.6, 0.4, 0.6)), ((5.9, 1.2, 1.7), (1.5, -0.4, 0.7)), ((3.2, 0.5, 1.5), (4.9, 2.6, 0.5)), ((3.3, 0.6, 1.4), (4.6, -2.0, 0.6)))):
        cam = bpy.data.objects.new('cam', bpy.data.cameras.new('cam'))
        cam.data.lens = 20
        cam.location = eye
        cam.rotation_euler = (Vector(to) - Vector(eye)).to_track_quat('-Z', 'Y').to_euler()
        scene.collection.objects.link(cam)
        scene.camera = cam
        scene.render.filepath = path + '-%d.png' % n
        bpy.ops.render.render(write_still=True)


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--quick', action='store_true', help='small and grainy, to try a change')
    p.add_argument('--look', metavar='PICTURE', help='also save a picture made by Blender')
    a = p.parse_args()
    began = time.time()
    say = lambda text: print('%4.0f s  %s' % (time.time() - began, text), flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    drawn = {name: draw() for name, draw in paints.PICTURES.items()}
    for name, image in drawn.items():
        image.save(OUT / (name + '.webp'), quality=88, method=6)
    build()
    say('built, %d pieces' % len(made))
    paint_for_light(drawn)
    wholes = {atlas: join(atlas) for atlas in ('shell', 'things')}
    for ob in list(bpy.data.objects):
        if ob.name not in wholes:
            bpy.data.objects.remove(ob)
    if a.look:
        picture_of(a.look, drawn)
        return
    found, top = [], {}
    for atlas, ob in wholes.items():
        unfold(ob)
        found += parts(ob, atlas)
        say('%s unfolded, %d corners' % (atlas, len(ob.data.loops)))
    size, samples = (1024, 24) if a.quick else (2048, 110)
    for when in ('day', 'night'):
        lights(when)
        for atlas, ob in wholes.items():
            light = clean(bake(ob, size, samples))
            most = float(np.percentile(light.max(-1)[light.max(-1) > 0], 99.9 if atlas == 'shell' else 99.5))
            most = min(most, 14.0)
            shown = np.clip(light / most, 0, 1) ** (1 / 2.2)
            Image.fromarray((shown[::-1] * 255 + 0.5).astype(np.uint8)).save(OUT / ('%s-%s.webp' % (atlas, when)), quality=92, method=6)
            top['%s-%s' % (atlas, when)] = round(most, 3)
            say('%s %s light done, brightest %.2f' % (atlas, when, most))
    used = {name: {k: v for k, v in m.items()} for name, m in MATERIALS.items()}
    data = {'built_from': ROOM, 'sun': list(SUN), 'door': DOOR, 'gap': [DOOR[0] - 0.02 + (GAP[0] - 0.5) * 0.083, DOOR[0] - 0.02 + (GAP[-1] + 0.5) * 0.083],
            'globes': [[LAMP[0] + g[0], LAMP[1] + g[1], g[2]] for g in GLOBES], 'mirror': [B - 0.004, 0.62, S - 0.02, 0.02, H - 0.1], 'brightest': top, 'materials': used, 'parts': found}
    (OUT / 'room.js').write_text('/* Made by drone_app/room_build/build_room.py. Don\'t change it by hand. */\nexport default ' + json.dumps(data, separators=(',', ':')) + ';\n')
    say('saved, %.1f MB' % (sum(f.stat().st_size for f in OUT.iterdir()) / 1e6))


if __name__ == '__main__':
    main()
