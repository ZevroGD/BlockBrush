# SPDX-License-Identifier: GPL-3.0-or-later
bl_info = {"name": "BlockBrush", "author": "ZevroGD", "version": (0, 12, 0),
           "blender": (5, 0, 0), "location": "View3D > N panel > BlockBrush",
           "category": "Object"}

import bpy, gzip, json, os, random, struct, tempfile, zipfile
import numpy as np
from bpy_extras import view3d_utils
from bpy_extras.io_utils import ExportHelper
from mathutils import Vector, noise
import gpu
from gpu_extras.batch import batch_for_shader

# block id: approximate preview colour (sRGB)
def _rows(text):
    return {n: tuple(bytes.fromhex(h)) for n, h in (x.split(":") for x in text.split())}

BLOCKS = _rows("""
stone:7d7d7d smooth_stone:9f9f9f cobblestone:7f7f7f mossy_cobblestone:6e7f5f stone_bricks:7a7a7a
mossy_stone_bricks:737969 cracked_stone_bricks:767676 andesite:888889 polished_andesite:848786
diorite:bcbcbd polished_diorite:c0c1c2 granite:956756 polished_granite:9a6a59 deepslate:505053
cobbled_deepslate:4d4d51 deepslate_bricks:464647 deepslate_tiles:363637 tuff:6c6d66 calcite:dfe0dc
dripstone_block:866b5c blackstone:2a2429 polished_blackstone:353038 basalt:49484d obsidian:0f0a18
bedrock:555555 dirt:866043 coarse_dirt:77553b rooted_dirt:90674c grass_block:5f9f35 podzol:5b3f18
mycelium:6f6265 mud:3c393c packed_mud:8e6a4f mud_bricks:89674f clay:a0a6b3 gravel:83807e
sand:dbcfa3 red_sand:be6621 sandstone:d8cb9b smooth_sandstone:dfd6aa red_sandstone:ba631d
moss_block:596d2d snow_block:f9fefe packed_ice:8db4fa blue_ice:74a7fd bricks:966153
nether_bricks:2c151a red_nether_bricks:450709 netherrack:622626 end_stone:dbde9e
end_stone_bricks:dae0a2 purpur_block:a97da9 quartz_block:ebe5de smooth_quartz:ece6df
prismarine:639c97 prismarine_bricks:63ab9e dark_prismarine:335b4b sea_lantern:acc7be
glowstone:ab8354 shroomlight:f09246 magma_block:8e3f1f soul_sand:513e32 amethyst_block:8561bf
coal_block:100f0f iron_block:dcdcdc gold_block:f6d03d diamond_block:62ede4 emerald_block:2acb57
lapis_block:1e438c redstone_block:af1805 copper_block:c06b4f oxidized_copper:52a284
netherite_block:423d3f honeycomb_block:e5941d bone_block:d1ceb3 hay_block:a68b0c
melon:6f911e pumpkin:c67618 sponge:c3c04a bookshelf:756042
oak_planks:a2824e spruce_planks:735531 birch_planks:c0af79 jungle_planks:a07351
acacia_planks:a85a32 dark_oak_planks:42 mangrove_planks:763631 cherry_planks:e3b3ac
bamboo_planks:c1ad50 crimson_planks:653147 warped_planks:2b6963
oak_log:6d5533 spruce_log:3a2510 birch_log:d8d7d2 jungle_log:554419 acacia_log:676157
dark_oak_log:3c2e1a mangrove_log:544329 cherry_log:36212c
oak_leaves:48731f spruce_leaves:3d5f3d birch_leaves:5f7c41 jungle_leaves:3f8a1b
acacia_leaves:4a7a20 dark_oak_leaves:36591a mangrove_leaves:4f7a2a cherry_leaves:e5adc2
azalea_leaves:5a7329 terracotta:985e43 glass:c8e4ea
""".replace("dark_oak_planks:42 ", "dark_oak_planks:422b15 "))

for wood in "oak spruce birch jungle acacia dark_oak mangrove cherry".split():
    BLOCKS[wood + "_wood"] = BLOCKS[wood + "_log"]

BLOCKS.update(water=(52, 95, 218), poppy=(200, 40, 35), dandelion=(250, 220, 40))

DYES = ("white orange magenta light_blue yellow lime pink gray light_gray cyan purple blue "
        "brown green red black").split()
for family, colours in {
    "concrete": "cfd5d6 e06101 a9309f 2389c7 f1af15 5ea919 d6658f 373a3e 7d7d73 157788 64209c 2d2f8f 603c20 495b24 8e2121 080a0f",
    "wool": "eaeced f17613 bd44b3 3aafd9 f8c527 70b919 ed8dac 3e4447 8e8e86 158991 792aac 353a9d 724728 546d1b a12722 15151a",
    "terracotta": "d2b2a1 a15325 95586c 716c89 ba8523 677535 a14e4e 392a24 876b62 575b5b 764656 4a3b5b 4d3323 4c532a 8f3d2e 251610",
}.items():
    for dye, h in zip(DYES, colours.split()):
        BLOCKS[dye + "_" + family] = tuple(bytes.fromhex(h))
ITEMS = [(k, k.replace("_", " ").title(), "") for k in BLOCKS]
PREVIEW = "BlockBrush Preview"
_cache = {"cells": {}}
# tree: (wood, shape, default height, default radius)
TREES = {"oak": ("oak", "ROUND", 7, 3), "big_oak": ("oak", "BRANCHED", 12, 5), "birch": ("birch", "ROUND", 8, 2),
    "spruce": ("spruce", "CONE", 12, 4), "jungle": ("jungle", "BRANCHED", 18, 5),
    "dark_oak": ("dark_oak", "ROUND", 8, 5), "acacia": ("acacia", "FLAT", 7, 4),
    "cherry": ("cherry", "BRANCHED", 9, 5), "willow": ("oak", "WILLOW", 9, 5), "palm": ("jungle", "PALM", 11, 5)}

# blocks whose texture file is not simply <block id>.png
TEXTURE = {"grass_block": "grass_block_top", "smooth_sandstone": "sandstone_top",
    "smooth_quartz": "quartz_block_bottom", "quartz_block": "quartz_block_side", "snow_block": "snow",
    "melon": "melon_side", "pumpkin": "pumpkin_side", "hay_block": "hay_block_side",
    "bone_block": "bone_block_side", "mycelium": "mycelium_top", "podzol": "podzol_top",
    "basalt": "basalt_side", "magma_block": "magma",
    **{w + "_wood": w + "_log" for w in "oak spruce birch jungle acacia dark_oak mangrove cherry".split()}}
TINT = {"grass_block": "91bd59", "oak_leaves": "77ab2f", "jungle_leaves": "77ab2f", "acacia_leaves": "77ab2f",
    "dark_oak_leaves": "77ab2f", "mangrove_leaves": "77ab2f", "birch_leaves": "80a755", "spruce_leaves": "619961"}
FALLING = {"sand", "red_sand", "gravel"}

def read_jar(path):
    """Average colour of each block's texture, from the user's own client .jar."""
    out = {}
    with zipfile.ZipFile(path) as jar, tempfile.TemporaryDirectory() as tmp:
        names = set(jar.namelist())
        for block in BLOCKS:
            entry = f"assets/minecraft/textures/block/{TEXTURE.get(block, block)}.png"
            if entry not in names:
                continue
            f = os.path.join(tmp, block + ".png")
            with open(f, "wb") as fh:
                fh.write(jar.read(entry))
            img = bpy.data.images.load(f)
            w, h = img.size
            px = np.array(img.pixels[:]).reshape(h, w, 4)[-w:]  # first animation frame
            bpy.data.images.remove(img)
            solid = px[px[..., 3] > 0.5][:, :3]
            if len(solid):
                rgb = solid.mean(0) * 255
                if block in TINT:
                    rgb = rgb * np.array(list(bytes.fromhex(TINT[block]))) / 255
                out[block] = [int(round(float(v))) for v in rgb]
    return out

def lab(rgb):
    """sRGB 0..1 (n x 3) to CIELAB, where distance roughly matches what eyes see."""
    lin = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    m = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
    xyz = lin @ m.T / np.array([0.9505, 1.0, 1.089])
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.stack([116 * f[:, 1] - 16, 500 * (f[:, 0] - f[:, 1]), 200 * (f[:, 1] - f[:, 2])], 1)

def palette_for(s):
    colours = {**BLOCKS, **json.loads(s.tex or "{}")}
    names = [n for n in colours if n not in {"glass", "water", "poppy", "dandelion"} and not n.endswith("_leaves")
             and not (s.no_falling and n in FALLING)
             and (s.palette == "ALL" or (n.endswith("_" + s.palette) and "glazed" not in n))]
    return names, np.array([colours[n] for n in names]) / 255

def match(s, cells, rgb):
    if not len(cells):
        return {}
    names, cols = palette_for(s)
    want = lab(rgb)
    if s.colour_dither:
        h = np.sin(cells @ np.array([12.9898, 78.233, 37.719])) * 43758.5453
        want[:, 0] += (h - np.floor(h) - 0.5) * s.colour_dither * 25
    have = lab(cols)
    out = {}
    for i in range(0, len(cells), 2000):
        best = ((want[i:i+2000, None] - have[None]) ** 2).sum(2).argmin(1)
        for c, k in zip(cells[i:i+2000].tolist(), best):
            out[tuple(c)] = names[k]
    return out

def srgb(lin):
    lin = np.clip(lin, 0, 1)
    return np.where(lin <= 0.0031308, lin * 12.92, 1.055 * lin ** (1 / 2.4) - 0.055)

def find_image(mat):
    if not mat or not mat.node_tree:
        return None
    nodes = mat.node_tree.nodes
    for n in nodes:
        if n.type == "BSDF_PRINCIPLED":
            for link in n.inputs["Base Color"].links:
                if link.from_node.type == "TEX_IMAGE":
                    return link.from_node.image
    return next((n.image for n in nodes if n.type == "TEX_IMAGE" and n.image), None)

def base_colour(mat):
    if mat and mat.node_tree:
        for n in mat.node_tree.nodes:
            if n.type == "BSDF_PRINCIPLED":
                return srgb(np.array(n.inputs["Base Color"].default_value[:3]))
    return srgb(np.array(mat.diffuse_color[:3])) if mat else np.array([0.5, 0.5, 0.5])

def sampler(me, tris):
    """Returns f(triangle indices, weights k x 3) -> sRGBA (triangles x k x 4)."""
    mats = list(me.materials) or [None]
    mat_of = np.array([min(t.material_index, len(mats) - 1) for t in tris])
    loops = np.array([t.loops for t in tris])
    uv = me.uv_layers.active
    uvs = np.array([d.uv[:] for d in uv.data])[loops] if uv else None
    attr = me.color_attributes.active_color if me.color_attributes else None
    paint_col = None
    if attr:
        ids = loops if attr.domain == "CORNER" else np.array([t.vertices for t in tris])
        paint_col = np.array([d.color[:3] for d in attr.data])[ids]
    images = []
    for mat in mats:
        img, px = find_image(mat), None
        if img and uvs is not None and img.size[0]:
            px = np.empty(img.size[0] * img.size[1] * 4, np.float32)
            img.pixels.foreach_get(px)
            px = px.reshape(img.size[1], img.size[0], 4)
        images.append(px)
    def sample(idx, w):
        out = np.ones((len(idx), len(w), 4))
        for m in np.unique(mat_of[idx]):
            sel = mat_of[idx] == m
            px = images[m]
            if px is not None:
                at = np.einsum("kc,tcd->tkd", w, uvs[idx[sel]])
                xy = ((at % 1) * (px.shape[1], px.shape[0])).astype(int)
                out[sel] = px[xy[..., 1] % px.shape[0], xy[..., 0] % px.shape[1]]
            elif paint_col is not None:
                out[sel, :, :3] = srgb(np.einsum("kc,tcd->tkd", w, paint_col[idx[sel]]))
            else:
                out[sel, :, :3] = base_colour(mats[m])
        return out
    return sample

OFF = 1 << 20

def pack(c):
    return ((c[:, 0] + OFF) << 42) | ((c[:, 1] + OFF) << 21) | (c[:, 2] + OFF)

def unpack(k):
    m = (1 << 21) - 1
    return np.stack([(k >> 42) - OFF, ((k >> 21) & m) - OFF, (k & m) - OFF], 1)

def voxelize(obj, size, depsgraph, colours=None):
    """Surface cells of the mesh, one Blender unit / size = one block."""
    ev = obj.evaluated_get(depsgraph)
    me = ev.to_mesh()
    try:
        me.calc_loop_triangles()
        tris = list(me.loop_triangles)
        if not tris:
            return np.empty((0, 3), int)
        mw = np.array(ev.matrix_world)
        co = np.empty(len(me.vertices) * 3, np.float32)
        me.vertices.foreach_get("co", co)
        co = (co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]) / size
        corners = co[np.array([t.vertices for t in tris])]
        a, b, c = corners[:, 0], corners[:, 1], corners[:, 2]
        edge = np.max([np.linalg.norm(b - a, axis=1), np.linalg.norm(c - a, axis=1),
                       np.linalg.norm(c - b, axis=1)], axis=0)
        steps = (edge * 2).astype(int) + 1
        if ((steps + 1) * (steps + 2) // 2).sum() > 8_000_000:
            raise ValueError("Too detailed: increase Block Size")
        sample = sampler(me, tris) if colours is not None else None
        keys, sums = [], []
        for n in np.unique(steps):
            i, j = np.meshgrid(np.arange(n + 1), np.arange(n + 1))
            keep = i + j <= n
            u, v = i[keep] / n, j[keep] / n
            w = np.stack([1 - u - v, u, v], 1)
            group = np.nonzero(steps == n)[0]
            chunk = max(1, 200_000 // len(u))
            for at in range(0, len(group), chunk):
                idx = group[at:at + chunk]
                pts = np.einsum("kc,tcd->tkd", w, corners[idx]).reshape(-1, 3)
                key = pack(np.floor(pts + 1e-5).astype(np.int64))
                if sample:
                    rgba = sample(idx, w).reshape(-1, 4)
                    seen = rgba[:, 3] > 0.5
                    uniq, inv = np.unique(key[seen], return_inverse=True)
                    tot = [np.bincount(inv, rgba[seen, k], len(uniq)) for k in range(3)]
                    sums.append(np.stack(tot + [np.bincount(inv, minlength=len(uniq))], 1))
                else:
                    uniq = np.unique(key)
                keys.append(uniq)
    finally:
        ev.to_mesh_clear()
    every = np.concatenate(keys)
    uniq, inv = np.unique(every, return_inverse=True)
    cells = unpack(uniq)
    if sample:
        parts = np.concatenate(sums)
        tot = np.stack([np.bincount(inv, parts[:, k], len(uniq)) for k in range(4)], 1)
        colours.update(zip(map(tuple, cells.tolist()), tot[:, :3] / tot[:, 3:]))
    return cells

def fill(cells):
    """Fill enclosed space by flooding the outside of the bounding box."""
    if not len(cells):
        return cells
    lo = cells.min(0) - 1
    shape = cells.max(0) - lo + 2
    if np.prod(shape) > 2_000_000:
        raise ValueError("Too big for Solid fill: use Shell or a bigger Block Size")
    wall = {tuple(c) for c in (cells - lo).tolist()}
    seen, todo = {(0, 0, 0)}, [(0, 0, 0)]
    w, h, l = shape.tolist()
    while todo:
        x, y, z = todo.pop()
        for n in ((x+1,y,z), (x-1,y,z), (x,y+1,z), (x,y-1,z), (x,y,z+1), (x,y,z-1)):
            if 0 <= n[0] < w and 0 <= n[1] < h and 0 <= n[2] < l and n not in seen and n not in wall:
                seen.add(n)
                todo.append(n)
    inside = np.ones(shape, bool)
    inside[tuple(np.array(list(seen)).T)] = False
    return np.argwhere(inside) + lo

def paint(cells, s):
    """Height gradient with stable per-cell dithering."""
    if not len(cells):
        return {}
    stops = stops_of(s)
    if s.axis in {"RADIAL", "RING"}:
        dims = 3 if s.axis == "RADIAL" else 2
        mid = (cells.max(0) + cells.min(0)) / 2
        z = np.linalg.norm((cells - mid)[:, :dims], axis=1)
    else:
        z = cells[:, "XYZ".index(s.axis)]
    t = (z - z.min()) / max(1, z.max() - z.min()) * (len(stops) - 1)
    if s.reverse:
        t = len(stops) - 1 - t
    h = np.sin(cells @ np.array([12.9898, 78.233, 37.719]) + s.noise_seed) * 43758.5453
    noise = (h - np.floor(h) - 0.5) * s.dither
    idx = np.clip(np.rint(t + noise), 0, len(stops) - 1).astype(int)
    return {tuple(map(int, c)): stops[i] for c, i in zip(cells, idx)}

def material(name):
    mat = bpy.data.materials.get("BB_" + name)
    if not mat:
        mat = bpy.data.materials.new("BB_" + name)
        lin = [(c / 255) ** 2.2 for c in json.loads(bpy.context.scene.blockbrush.tex or "{}").get(name, BLOCKS[name])]
        mat.diffuse_color = (*lin, 1)
        mat.use_nodes = True
        mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (*lin, 1)
    return mat

FACES = [((1,0,0), [(1,0,0),(1,1,0),(1,1,1),(1,0,1)]),
         ((-1,0,0), [(0,0,0),(0,0,1),(0,1,1),(0,1,0)]),
         ((0,1,0), [(0,1,0),(0,1,1),(1,1,1),(1,1,0)]),
         ((0,-1,0), [(0,0,0),(1,0,0),(1,0,1),(0,0,1)]),
         ((0,0,1), [(0,0,1),(1,0,1),(1,1,1),(0,1,1)]),
         ((0,0,-1), [(0,0,0),(0,1,0),(1,1,0),(1,0,0)])]

def load_edits(s):
    return {tuple(e[:3]): e[3] for e in json.loads(s.edits or "[]")}

def save_edits(s, edits):
    s.edits = json.dumps([[*k, v] for k, v in edits.items()], separators=(",", ":"))

def compose(base, edits):
    """Generated blocks plus hand edits; an edit of None means erased."""
    out = {**base, **edits}
    return connect({k: v for k, v in out.items() if v})

def generate(s, depsgraph):
    if not s.source:
        return {}
    colours = {} if s.colour_mode == "MODEL" else None
    masks = None
    if s.detail:
        cells, masks = detailed(s, depsgraph, colours)
    else:
        cells = voxelize(s.source, s.size, depsgraph, colours)
        if s.fill == "SOLID":
            cells = fill(cells)
    def shaped(out):
        return {c: shape_of(b, masks[c]) if c in masks else b for c, b in out.items()} if masks else out
    if colours is None:
        return shaped(terrain_paint(cells, s) if s.colour_mode == "TERRAIN" else paint(cells, s))
    shell = np.array(list(colours), int).reshape(-1, 3)
    out = {tuple(c): s.block_a for c in cells.tolist()}  # inside of a solid build
    out.update(match(s, shell, np.array(list(colours.values())).reshape(-1, 3)))
    return shaped(out)

def tops_of(cells):
    top = {}
    for x, y, z in cells:
        if z > top.get((x, y), z - 1):
            top[(x, y)] = z
    return top

def terrain_paint(cells, s):
    """Grass, cliffs, snow, beaches and water from height and slope."""
    if not len(cells):
        return {}
    cells = [tuple(c) for c in cells.tolist()]
    top = tops_of(cells)
    low, high = min(c[2] for c in cells), max(c[2] for c in cells)
    sea = low + s.water_level - 1 if s.water_level else low - 9
    out = {}
    for x, y, z in cells:
        here = top[(x, y)]
        near = [top.get(n, here) for n in ((x+1, y), (x-1, y), (x, y+1), (x, y-1))]
        jitter = random.Random(x * 73856093 ^ y * 19349663 ^ s.noise_seed).uniform(-2, 2)
        snowy = z + jitter > low + (high - low) * s.snow_line
        if max(abs(here - n) for n in near) > s.cliff:
            block = s.rock_block
        elif here - z > 3:
            block = s.rock_block
        elif snowy:
            block = "snow_block"
        elif z <= sea + 1:
            block = "sand"
        else:
            block = "grass_block" if z == here else "dirt"
        out[(x, y, z)] = block
    for (x, y), here in top.items():
        for z in range(here + 1, sea + 1):
            out[(x, y, z)] = "water"
    return out

# ---- slabs and stairs ----
SHAPED = {b: (b, b) for b in """stone cobblestone mossy_cobblestone andesite polished_andesite diorite
    polished_diorite granite polished_granite cobbled_deepslate blackstone polished_blackstone sandstone
    smooth_sandstone red_sandstone smooth_quartz prismarine dark_prismarine""".split()}
for full, stem in [(w + "_planks", w) for w in "oak spruce birch jungle acacia dark_oak mangrove cherry bamboo crimson warped".split()] + [
        (b, b[:-1]) for b in "stone_bricks mossy_stone_bricks deepslate_bricks deepslate_tiles bricks mud_bricks nether_bricks red_nether_bricks prismarine_bricks end_stone_bricks".split()] + [
        ("quartz_block", "quartz"), ("purpur_block", "purpur")]:
    SHAPED[full] = (stem, full)
FROM_STEM = {stem: full for stem, full in SHAPED.values()}
FROM_STEM["smooth_stone"] = "smooth_stone"
PAIRS = {0b1010: "east", 0b0101: "west", 0b1100: "north", 0b0011: "south"}
SIDE = {"east": (0.5, 0, 1, 1), "west": (0, 0, 0.5, 1), "north": (0, 0.5, 1, 1), "south": (0, 0, 1, 0.5)}

def base(b):
    """Full block behind a block string such as oak_stairs[...]."""
    name = b.split("[")[0]
    if name == "snow":
        return "snow_block"
    for end in ("_slab", "_stairs"):
        if name.endswith(end):
            return FROM_STEM.get(name[:-len(end)], name)
    return name

def shape_of(block, mask):
    """mask: 8 half-size cells, bit = x + 2*y + 4*z."""
    low, high = mask & 15, mask >> 4
    nl, nh = bin(low).count("1"), bin(high).count("1")
    half, minor = ("bottom", high) if nl >= nh else ("top", low)
    big, small = max(nl, nh), min(nl, nh)
    # a half block only when one layer is clearly the flat part; otherwise keep walls solid
    stairs = big >= 3 and minor in PAIRS
    slab = small == 0 or (big >= 3 and small == 1)
    if not (stairs or slab):
        return block
    if block == "snow_block":
        return "snow[layers=4]" if half == "bottom" else block
    stem = SHAPED.get(block, (None,))[0]
    if stairs and stem:
        return f"{stem}_stairs[facing={PAIRS[minor]},half={half}]"
    if not slab:
        return block
    if block == "smooth_stone":
        stem = block
    return f"{stem}_slab[type={half}]" if stem else block

WAYS = {"north": (0, 1), "east": (1, 0), "south": (0, -1), "west": (-1, 0)}
ORDER = list(WAYS)  # clockwise

def stair_info(b):
    return b.split("facing=")[1].split(",")[0], "half=top" in b

def connect(cells):
    """Give stairs their corner shape, following Minecraft's own neighbour rules."""
    stairs = {c: stair_info(b) for c, b in cells.items() if "_stairs[" in b}
    for (x, y, z), (face, top) in stairs.items():
        def turned(way):
            """Facing of a same-half stair next door, if it runs across this one."""
            n = stairs.get((x + WAYS[way][0], y + WAYS[way][1], z))
            if n and n[1] == top and (ORDER.index(n[0]) - ORDER.index(face)) % 2:
                return n[0]
        def free(way):
            return stairs.get((x + WAYS[way][0], y + WAYS[way][1], z)) != (face, top)
        i = ORDER.index(face)
        back, left = ORDER[(i + 2) % 4], ORDER[(i + 3) % 4]
        shape, ahead, behind = "straight", turned(face), turned(back)
        if ahead and free(ORDER[(ORDER.index(ahead) + 2) % 4]):
            shape = "outer_left" if ahead == left else "outer_right"
        elif behind and free(behind):
            shape = "inner_left" if behind == left else "inner_right"
        b = cells[(x, y, z)].split(",shape=")[0].rstrip("]")
        cells[(x, y, z)] = f"{b},shape={shape}]"
    return cells

def quarter(a, b):
    p, q = SIDE[a], SIDE[b]
    return (max(p[0], q[0]), max(p[1], q[1]), min(p[2], q[2]), min(p[3], q[3]))

def boxes(b):
    """(x0, y0, z0, x1, y1, z1) parts of a partial block, or None for a cube."""
    if "[" not in b:
        return None
    if b.startswith("snow["):
        return [(0, 0, 0, 1, 1, 0.5)]
    top = "half=top" in b or "type=top" in b
    low, high = (0.5, 1) if top else (0, 0.5)
    out = [(0, 0, low, 1, 1, high)]
    if "_stairs" in b:
        face = stair_info(b)[0]
        i = ORDER.index(face)
        shape = b.split("shape=")[1].rstrip("]") if "shape=" in b else "straight"
        side = ORDER[(i + (3 if shape.endswith("left") else 1)) % 4]
        if shape.startswith("outer"):
            parts = [quarter(face, side)]
        else:
            parts = [SIDE[face]]
            if shape.startswith("inner"):
                parts.append(quarter(ORDER[(i + 2) % 4], side))
        for x0, y0, x1, y1 in parts:
            out.append((x0, y0, 0 if top else 0.5, x1, y1, 0.5 if top else 1))
    return out

def detailed(s, depsgraph, colours):
    """Voxelize at double resolution; return coarse cells and their octant masks."""
    fine_col = {} if colours is not None else None
    fine = voxelize(s.source, s.size / 2, depsgraph, fine_col)
    if s.fill == "SOLID":
        fine = fill(fine)
    masks, sums = {}, {}
    for x, y, z in fine.tolist():
        c = (x // 2, y // 2, z // 2)
        masks[c] = masks.get(c, 0) | 1 << (x % 2 + 2 * (y % 2) + 4 * (z % 2))
        if fine_col and (x, y, z) in fine_col:
            sums.setdefault(c, []).append(fine_col[(x, y, z)])
    if colours is not None:
        colours.update({c: np.mean(v, axis=0) for c, v in sums.items()})
    if s.colour_mode == "TERRAIN":  # ground has no floating halves
        masks = {c: m | (m >> 4) for c, m in masks.items()}
    return np.array(list(masks), int).reshape(-1, 3), masks

def rebuild(scene, depsgraph):
    s = scene.blockbrush
    _cache["base"] = generate(s, depsgraph)
    draw_blocks(scene, compose(_cache["base"], load_edits(s)))

CHUNK = 16

def chunk_of(c):
    return (c[0] // CHUNK, c[1] // CHUNK, c[2] // CHUNK)

def previews():
    return {o.name: o for o in bpy.data.objects if o.get("blockbrush")}

def chunk_mesh(cells, keys, size):
    """Mesh for one chunk; keys are the sorted cells of it and its neighbours."""
    partial = {c: b for c, b in cells.items() if "[" in b}
    cells = {c: b for c, b in cells.items() if "[" not in b}
    names = sorted(set(cells.values()) | {base(b) for b in partial.values()})
    index = {n: i for i, n in enumerate(names)}
    pos = np.array(list(cells), np.int64).reshape(-1, 3)
    mat = np.array([index[b] for b in cells.values()], np.int32)
    quads, mats = [np.empty((0, 4, 3))], [np.empty(0, np.int32)]
    for d, quad in FACES:
        near = pack(pos + d)
        at = np.minimum(np.searchsorted(keys, near), max(len(keys) - 1, 0))
        exposed = keys[at] != near if len(keys) else np.ones(len(near), bool)
        quads.append(pos[exposed][:, None] + np.array(quad))
        mats.append(mat[exposed])
    for c, b in partial.items():
        for box in boxes(b):
            lo, hi = np.array(box[:3]), np.array(box[3:])
            quads.append(np.array([lo + np.array(q) * (hi - lo) for _, q in FACES]) + c)
            mats.append(np.full(6, index[base(b)], np.int32))
    verts = np.concatenate(quads).reshape(-1, 3) * size
    me = bpy.data.meshes.new(PREVIEW)
    me.from_pydata(verts.tolist(), [], np.arange(len(verts)).reshape(-1, 4).tolist())
    for n in names:
        me.materials.append(material(n))
    me.polygons.foreach_set("material_index", np.concatenate(mats))
    return me

def remove_object(ob):
    me = ob.data
    bpy.data.objects.remove(ob)
    if me and not me.users:
        bpy.data.meshes.remove(me)

def draw_blocks(scene, cells):
    """Redraw only the chunks whose blocks changed."""
    s = scene.blockbrush
    old, chunks = _cache.get("cells", {}), _cache.get("chunks", {})
    objects = previews()
    full = (not old or s.size != _cache.get("size") or
            any(f"{PREVIEW} {k}" not in objects for k in chunks))
    if full:
        for ob in objects.values():
            remove_object(ob)
        old, chunks, objects = {}, {}, {}
    changed = [c for c, b in cells.items() if old.get(c) != b]
    changed += [c for c in old if c not in cells]
    dirty = set()
    for c in changed:
        k = chunk_of(c)
        dirty.add(k)
        if c in cells:
            chunks.setdefault(k, {})[c] = cells[c]
        else:
            chunks.get(k, {}).pop(c, None)
        if (c in old) != (c in cells) or "[" in old.get(c, "") + cells.get(c, ""):  # neighbour chunk may gain or lose a face
            for d, _ in FACES:
                dirty.add(chunk_of((c[0]+d[0], c[1]+d[1], c[2]+d[2])))
    for k in dirty:
        name = f"{PREVIEW} {k}"
        ob = objects.get(name)
        if not chunks.get(k):
            chunks.pop(k, None)
            if ob:
                remove_object(ob)
            continue
        near = [k] + [(k[0]+d[0], k[1]+d[1], k[2]+d[2]) for d, _ in FACES]
        keys = np.sort(pack(np.array([c for n in near for c, b in chunks.get(n, {}).items() if "[" not in b],
                                np.int64).reshape(-1, 3)))
        me = chunk_mesh(chunks[k], keys, s.size)
        if ob:
            previous = ob.data
            ob.data = me
            bpy.data.meshes.remove(previous)
        else:
            ob = bpy.data.objects.new(name, me)
            ob["blockbrush"] = True
            ob.hide_select = True
            scene.collection.objects.link(ob)
    _cache.update(cells=cells, chunks=chunks, size=s.size)
    if changed:
        _cache.pop("ray_key", None)

def tick():
    try:
        rebuild(bpy.context.scene, bpy.context.evaluated_depsgraph_get())
    except ValueError as e:
        print("BlockBrush:", e)
    return None

def schedule(*_):
    if not bpy.app.timers.is_registered(tick):
        bpy.app.timers.register(tick, first_interval=0.2)

def changed(self, context):
    schedule()

@bpy.app.handlers.persistent
def on_change(scene, depsgraph):
    s = scene.blockbrush
    if s.live and s.source and any(u.id.original == s.source and
            (u.is_updated_geometry or u.is_updated_transform) for u in depsgraph.updates):
        schedule()

# ---- brushes ----
def raycast(cells, origin, direction, size):
    """First block hit and the empty cell before it; else the ground (z=0)."""
    o = np.array(origin) / size
    d = np.array(direction, dtype=float)
    d /= np.linalg.norm(d)
    if cells:
        key = (id(cells), len(cells))
        if _cache.get("ray_key") != key:
            _cache.update(ray_key=key, ray_pts=np.array(list(cells), dtype=float))
        pts = _cache["ray_pts"]
        inv = 1 / np.where(np.abs(d) < 1e-9, 1e-9, d)
        a, b = (pts - o) * inv, (pts + 1 - o) * inv
        near, far = np.minimum(a, b).max(1), np.maximum(a, b).min(1)
        near = np.where((far >= near) & (far > 0), near, np.inf)
        k = int(near.argmin())
        if np.isfinite(near[k]):
            hit = tuple(int(v) for v in pts[k])
            before = tuple(int(v) for v in np.floor(o + d * (near[k] - 1e-4)))
            return hit, before
    if d[2] < -1e-6 and o[2] > 0:
        p = o - d * (o[2] / d[2])
        cell = (int(np.floor(p[0])), int(np.floor(p[1])), 0)
        return None, cell
    return None, None

def ball(centre, radius, shape="SPHERE"):
    r = radius - 1
    for x in range(-r, r + 1):
        for y in range(-r, r + 1):
            for z in ((0,) if shape == "DISC" else range(-r, r + 1)):
                if shape == "CUBE" or x*x + y*y + z*z <= r * r + r * 0.5:
                    yield (centre[0] + x, centre[1] + y, centre[2] + z)

def stops_of(s):
    return [s.block_a, s.block_b, s.block_c, s.block_d, s.block_e][:s.stops]

def dab(s, cells, edits, hit, before):
    tool = s.tool
    centre = before if tool == "ADD" or hit is None else hit
    if centre is None or (hit is None and tool not in {"ADD", "TREE"}):
        return
    if tool == "TREE":
        edits.update(tree(s, before if before else centre))
        return
    for c in ball(centre, s.radius, s.shape):
        if s.density < 1 and tool in {"PAINT", "MIX", "ADD"} and random.random() > s.density:
            continue
        if s.use_mask and tool in {"PAINT", "MIX", "ERASE"} and cells.get(c) != s.mask_block:
            continue
        if tool == "ADD":
            if c not in cells:
                edits[c] = s.brush_block
        elif tool == "RESTORE":
            edits.pop(c, None)
        elif c in cells:
            if tool == "PAINT":
                edits[c] = s.brush_block
            elif tool == "ERASE":
                edits[c] = None
            elif tool == "MIX":
                edits[c] = random.choice(stops_of(s))

def fade(s, edits, stroke, start, end):
    """Gradient along the drag direction, dithered."""
    axis = np.subtract(end, start).astype(float)
    length = axis @ axis
    stops = stops_of(s)
    for c in stroke:
        t = np.subtract(c, start) @ axis / length if length else 0
        t = np.clip(t, 0, 1) * (len(stops) - 1) + (random.random() - 0.5) * s.dither
        edits[c] = stops[int(np.clip(round(float(t)), 0, len(stops) - 1))]

def line(a, b):
    """Connected blocks from a to b."""
    n = int(np.abs(np.subtract(b, a)).max()) * 2 + 1
    return {tuple(int(round(float(a[k] + (b[k] - a[k]) * i / n))) for k in range(3)) for i in range(n + 1)}

def tree(s, root):
    x, y, z = root
    wood, shape = TREES[s.tree_type][:2]
    rng = random.Random(hash((root, s.seed)))
    h = max(3, s.tree_height + rng.randint(-s.variation, s.variation))
    r = s.tree_width
    leaf = wood + "_leaves" if s.leaf_block == "AUTO" else s.leaf_block
    log = wood + "_log" if s.trunk_block == "AUTO" else s.trunk_block
    bark = wood + "_wood" if s.trunk_block == "AUTO" else s.trunk_block
    leaves, trunk = {}, {}

    def blob(c, rad, tall):
        for dx in range(-rad, rad + 1):
            for dy in range(-rad, rad + 1):
                for dz in range(-rad, rad + 1):
                    d = (dx*dx + dy*dy) / max(1, rad*rad) + (dz / max(1, tall)) ** 2
                    if d <= 1 and (d < 0.6 or rng.random() < s.leaf_density):
                        leaves[(c[0]+dx, c[1]+dy, c[2]+dz)] = leaf

    lean = s.lean + (0.35 if shape == "PALM" else 0)
    angle = rng.uniform(0, 6.283)
    def at(k):
        off = lean * h * (k / h) ** 2
        return (x + round(off * float(np.cos(angle))), y + round(off * float(np.sin(angle))), z + k)

    thick = 1 if shape == "PALM" else s.thickness
    prev = at(0)
    for k in range(h):
        cur = at(k)
        wide = max(1, round(thick * (1 - s.taper * k / h)))
        for c in line(prev, cur):
            for dx in range(wide):
                for dy in range(wide):
                    trunk[(c[0]+dx, c[1]+dy, c[2])] = log
        prev = cur
    top = at(h - 1)

    def limb(start, turn, length, level):
        reach = length * float(np.cos(np.radians(s.branch_angle)))
        rise = length * float(np.sin(np.radians(s.branch_angle)))
        def point(f, bend):
            a = turn + bend * f
            return (start[0] + round(reach * f * float(np.cos(a))), start[1] + round(reach * f * float(np.sin(a))),
                    start[2] + round(rise * f + s.curve * length * 0.5 * f * (1 - f)))
        bend = s.curve * rng.uniform(-1, 1)
        prev = start
        for f in (0.25, 0.5, 0.75, 1):
            cur = point(f, bend)
            for c in line(prev, cur):
                trunk.setdefault(c, bark)
            prev = cur
        if level < s.branch_levels:
            for side in (-1, 1):
                limb(point(0.6, bend), turn + side * rng.uniform(0.5, 1.0), max(2, length * 0.6), level + 1)
        size = max(1, round(r * s.clump))
        blob(prev, size, max(1, round(size * s.canopy_height)))

    if shape == "CONE":
        for k in range(max(2, h // 3), h + 2):
            rr = max(0, round(r * (h + 1 - k) / h))
            if rr and k % 2:
                rr -= 1
            c = at(min(k, h - 1))
            for dx in range(-rr, rr + 1):
                for dy in range(-rr, rr + 1):
                    if dx*dx + dy*dy <= rr*rr + 0.5:
                        leaves[(c[0]+dx, c[1]+dy, z+k)] = leaf
    elif shape == "PALM":
        fronds = max(5, s.branches + 2)
        for i in range(fronds):
            turn = angle + i * 6.283 / fronds + rng.uniform(-0.2, 0.2)
            mid = (top[0] + round(r * 0.6 * float(np.cos(turn))), top[1] + round(r * 0.6 * float(np.sin(turn))), top[2] + 2)
            end = (top[0] + round(r * float(np.cos(turn))), top[1] + round(r * float(np.sin(turn))), top[2])
            for c in line((top[0], top[1], top[2] + 1), mid) | line(mid, end):
                leaves[c] = leaf
    else:
        for i in range(s.branches if shape != "ROUND" or s.branch_levels > 1 else 0):
            turn = angle + i * 6.283 / max(1, s.branches) + rng.uniform(-0.4, 0.4)
            low = min(h - 1, int(h * s.branch_start))
            limb(at(rng.randint(low, max(low, h - 2))), turn, max(2, r * s.branch_length * rng.uniform(0.8, 1.2)), 1)
        flat = {"FLAT": 0.35, "WILLOW": 0.6}.get(shape, 0.8)
        blob(top, r, max(1, round(r * flat * s.canopy_height / 0.7)))
        if shape == "WILLOW":
            for c in list(leaves):
                far = (c[0]-top[0])**2 + (c[1]-top[1])**2 >= (r * 0.6) ** 2
                if far and rng.random() < 0.35:
                    for k in range(1, rng.randint(2, max(2, h - 3))):
                        leaves[(c[0], c[1], c[2] - k)] = leaf
    if s.roots:
        for i in range(5):
            turn = angle + i * 1.2566
            end = (x + round(s.roots * float(np.cos(turn))), y + round(s.roots * float(np.sin(turn))), z)
            for c in line((x, y, z + min(2, s.roots)), end):
                trunk.setdefault(c, bark)
    return {**leaves, **trunk}

PRESETS = {
    "MOUNTAIN": ("Mountain", "deepslate", "stone", "snow_block"),
    "MOSSY": ("Mossy Ruin", "mossy_cobblestone", "cobblestone", "stone_bricks"),
    "SUNSET": ("Sunset", "purple_concrete", "red_concrete", "orange_concrete"),
    "DESERT": ("Desert", "red_sandstone", "sandstone", "smooth_sandstone"),
    "OCEAN": ("Ocean", "blue_concrete", "cyan_concrete", "light_blue_concrete"),
}
RUNNING = {"brush": False, "cursor": None}

def draw_cursor():
    cell = RUNNING["cursor"]
    s = bpy.context.scene.blockbrush
    if cell is None:
        return
    r = 0 if s.tool == "TREE" else s.radius - 1
    lo = [(v - r) * s.size for v in cell]
    d = (2 * r + 1) * s.size
    pts = [tuple(lo[k] + d * (i >> k & 1) for k in range(3)) for i in range(8)]
    lines = [(i, i | 1 << k) for i in range(8) for k in range(3) if not i >> k & 1]
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    p = prefs()
    shader.uniform_float("color", tuple(p.colour) if p else (1, 0.8, 0.1, 1))
    batch_for_shader(shader, "LINES", {"pos": pts}, indices=lines).draw(shader)

class Preset(bpy.types.Operator):
    bl_idname = "blockbrush.preset"
    bl_label = "Gradient Preset"
    bl_description = "Fill the three gradient slots with a matching set"
    bl_options = {"UNDO"}
    name: bpy.props.EnumProperty(name="Preset", items=[(k, v[0], "") for k, v in PRESETS.items()])
    def execute(self, context):
        s = context.scene.blockbrush
        s.stops = 3
        s.block_a, s.block_b, s.block_c = PRESETS[self.name][1:]
        return {"FINISHED"}

def counts():
    out = {}
    for b in _cache.get("cells", {}).values():
        b = b.split("[")[0]
        out[b] = out.get(b, 0) + 1
    return sorted(out.items(), key=lambda kv: -kv[1])

def pretty(b):
    return b.replace("_", " ").title()

class CopyList(bpy.types.Operator):
    bl_idname = "blockbrush.copy_list"
    bl_label = "Copy Block List"
    bl_description = "Copy the materials needed to the clipboard"
    def execute(self, context):
        context.window_manager.clipboard = "\n".join(
            f"{pretty(b)}: {n} ({n // 64} stacks + {n % 64})" for b, n in counts())
        self.report({"INFO"}, "Block list copied")
        return {"FINISHED"}

class Brush(bpy.types.Operator):
    bl_idname = "blockbrush.brush"
    bl_label = "Start Brush"
    bl_description = "Drag to paint. Ctrl+click picks a block, [ ] resizes, Ctrl+Z undoes, Esc finishes"

    def invoke(self, context, event):
        if context.area.type != "VIEW_3D" or context.mode != "OBJECT":
            self.report({"ERROR"}, "Use in the 3D viewport, in Object Mode")
            return {"CANCELLED"}
        if RUNNING["brush"]:
            return {"CANCELLED"}
        s = context.scene.blockbrush
        rebuild(context.scene, context.evaluated_depsgraph_get())
        self.history, self.down, self.last = [], False, None
        context.window_manager.modal_handler_add(self)
        RUNNING.update(brush=True, cursor=None)
        self.handle = bpy.types.SpaceView3D.draw_handler_add(draw_cursor, (), "WINDOW", "POST_VIEW")
        context.area.header_text_set("BlockBrush: drag to paint | Ctrl+click pick | [ ] size | Ctrl+Z undo | Esc finish")
        return {"RUNNING_MODAL"}

    def mouse(self, context, event):
        """Ray under the cursor, or None if it is not over the bare viewport."""
        area = context.area
        def inside(r):
            return r.x <= event.mouse_x < r.x + r.width and r.y <= event.mouse_y < r.y + r.height
        if any(inside(r) for r in area.regions if r.type != "WINDOW" and r.width > 1 and r.height > 1):
            return None
        for r in area.regions:
            if r.type == "WINDOW" and inside(r):
                xy = (event.mouse_x - r.x, event.mouse_y - r.y)
                rv3d = area.spaces.active.region_3d
                d = view3d_utils.region_2d_to_vector_3d(r, rv3d, xy)
                o = view3d_utils.region_2d_to_origin_3d(r, rv3d, xy)
                if not rv3d.is_perspective:
                    o = o - d * 10000
                return o, d
        return None

    def stroke(self, context, ray):
        s = context.scene.blockbrush
        hit, before = raycast(self.frozen, *ray, s.size)
        target = before if s.tool in {"ADD", "TREE"} or hit is None else hit
        if target is None or target == self.last:
            return
        self.last = target
        if s.tool == "GRADIENT":
            if hit:
                self.start = self.start or hit
                self.end = hit
                self.picked.update(c for c in ball(hit, s.radius, s.shape) if c in self.frozen)
            return
        dab(s, self.frozen, self.edits, hit, before)
        if s.mirror and _cache.get("base"):
            xs = [c[0] for c in _cache["base"]]
            m = min(xs) + max(xs)
            flip = lambda c: None if c is None else (m - c[0], c[1], c[2])
            dab(s, self.frozen, self.edits, flip(hit), flip(before))
        draw_blocks(context.scene, compose(_cache["base"], self.edits))

    def finish(self, context):
        bpy.types.SpaceView3D.draw_handler_remove(self.handle, "WINDOW")
        RUNNING.update(brush=False, cursor=None)
        if context.area:
            context.area.header_text_set(None)
            context.area.tag_redraw()

    def cancel(self, context):
        self.finish(context)

    def modal(self, context, event):
        if context.area is None:
            self.finish(context)
            return {"CANCELLED"}
        s = context.scene.blockbrush
        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            if self.down:
                save_edits(s, self.edits)
            self.finish(context)
            bpy.ops.ed.undo_push(message="BlockBrush")
            return {"FINISHED"}
        if event.type == "Z" and event.ctrl and event.value == "PRESS":
            if self.history and not self.down:
                s.edits = self.history.pop()
                draw_blocks(context.scene, compose(_cache["base"], load_edits(s)))
            return {"RUNNING_MODAL"}
        if event.type in {"LEFT_BRACKET", "RIGHT_BRACKET"} and event.value == "PRESS":
            s.radius += 1 if event.type == "RIGHT_BRACKET" else -1
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            ray = self.mouse(context, event)
            if not ray:
                return {"PASS_THROUGH"}
            if event.ctrl:
                hit = raycast(_cache["cells"], *ray, s.size)[0]
                block = base(_cache["cells"].get(hit, ""))
                if block in BLOCKS:
                    s.brush_block = block
                    self.report({"INFO"}, "Picked " + pretty(block))
                return {"RUNNING_MODAL"}
            self.down, self.last = True, None
            self.edits = load_edits(s)
            self.history.append(s.edits)
            self.frozen = dict(_cache["cells"])  # stops strokes tunnelling
            self.start = self.end = None
            self.picked = set()
            self.stroke(context, ray)
            return {"RUNNING_MODAL"}
        if event.type == "MOUSEMOVE":
            ray = self.mouse(context, event)
            cell = None
            if ray:
                hit, before = raycast(_cache["cells"], *ray, s.size)
                cell = before if s.tool in {"ADD", "TREE"} or hit is None else hit
            RUNNING["cursor"] = cell
            context.area.tag_redraw()
        if event.type == "MOUSEMOVE" and self.down and s.tool != "TREE":
            ray = self.mouse(context, event)
            if ray:
                self.stroke(context, ray)
            return {"RUNNING_MODAL"}
        if event.type == "LEFTMOUSE" and event.value == "RELEASE" and self.down:
            self.down = False
            if s.tool == "GRADIENT" and self.start:
                fade(s, self.edits, self.picked, self.start, self.end)
                draw_blocks(context.scene, compose(_cache["base"], self.edits))
            save_edits(s, self.edits)
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}

class ClearEdits(bpy.types.Operator):
    bl_idname = "blockbrush.clear"
    bl_label = "Clear Hand Edits"
    bl_options = {"UNDO"}
    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)
    def execute(self, context):
        context.scene.blockbrush.edits = ""
        rebuild(context.scene, context.evaluated_depsgraph_get())
        return {"FINISHED"}

class FitHeight(bpy.types.Operator):
    bl_idname = "blockbrush.fit"
    bl_label = "Fit to Height"
    bl_description = "Set Block Size so the model is this many blocks tall (approximate)"
    bl_options = {"UNDO"}
    def execute(self, context):
        s = context.scene.blockbrush
        if not s.source:
            self.report({"ERROR"}, "Convert a model first")
            return {"CANCELLED"}
        z = [(s.source.matrix_world @ Vector(c)).z for c in s.source.bound_box]
        if max(z) - min(z) <= 0:
            self.report({"ERROR"}, "Model has no height")
            return {"CANCELLED"}
        s.size = (max(z) - min(z)) / max(1, s.height - 0.5)
        return {"FINISHED"}

@bpy.app.handlers.persistent
def on_reload(*_):
    _cache.clear()
    _cache["cells"] = {}
    schedule()

# ---- Sponge .schem v2 (gzipped NBT) ----
def tag(kind, name, payload):
    n = name.encode()
    return struct.pack(">BH", kind, len(n)) + n + payload

def orient(cells, turns, mirror):
    out = {}
    for (x, y, z), b in cells.items():
        if mirror:
            x = -x
        for _ in range(int(turns)):
            x, y = y, -x
        ways = ["north", "east", "south", "west"]
        if "facing=" in b:
            way = b.split("facing=")[1].split(",")[0]
            i = ways.index(way)
            if mirror and i % 2:
                i = (i + 2) % 4
            b = b.replace("facing=" + way, "facing=" + ways[(i + int(turns)) % 4])
            if mirror:
                b = b.replace("_left", "_L").replace("_right", "_left").replace("_L", "_right")
        out[(x, y, z)] = b
    return out

def write_schem(path, cells, data_version):
    # Minecraft: Y is up, Blender's +Y is north (-Z)
    mc = {(x, z, -y): "minecraft:" + b + ("[persistent=true]" if b.endswith("_leaves") else "")
          for (x, y, z), b in cells.items()}
    lo = [min(p[i] for p in mc) for i in range(3)]
    w, h, l = (max(p[i] for p in mc) - lo[i] + 1 for i in range(3))
    if max(w, h, l) > 32767 or w * h * l > 20_000_000:
        raise ValueError("Build too large to export")
    palette = {"minecraft:air": 0}
    for b in sorted(set(mc.values())):
        palette[b] = len(palette)
    ids = np.zeros(w * h * l, dtype=np.int32)
    for (x, y, z), b in mc.items():
        ids[(x-lo[0]) + (z-lo[2]) * w + (y-lo[1]) * w * l] = palette[b]
    if len(palette) <= 128:
        data = ids.astype(np.uint8).tobytes()
    else:
        data = bytearray()
        for v in ids.tolist():
            while v > 127:
                data.append(v & 127 | 128)
                v >>= 7
            data.append(v)
    body = (tag(3, "Version", struct.pack(">i", 2)) +
            tag(3, "DataVersion", struct.pack(">i", data_version)) +
            tag(2, "Width", struct.pack(">h", w)) +
            tag(2, "Height", struct.pack(">h", h)) +
            tag(2, "Length", struct.pack(">h", l)) +
            tag(11, "Offset", struct.pack(">iiii", 3, 0, 0, 0)) +
            tag(3, "PaletteMax", struct.pack(">i", len(palette))) +
            tag(10, "Palette", b"".join(tag(3, k, struct.pack(">i", v)) for k, v in palette.items()) + b"\0") +
            tag(7, "BlockData", struct.pack(">i", len(data)) + bytes(data)))
    with gzip.open(path, "wb") as f:
        f.write(tag(10, "Schematic", body + b"\0"))

AUTO = [("AUTO", "Match Tree Type", "")] + ITEMS
VERSIONS = [("3465", "Java 1.20.1", ""), ("3700", "Java 1.20.4", ""),
            ("3955", "Java 1.21.1", ""), ("4189", "Java 1.21.4", "")]

def prefs():
    addon = bpy.context.preferences.addons.get(__name__)
    return addon.preferences if addon else None

def apply_defaults(s):
    p = prefs()
    if p:
        for k in ("data_version", "height", "block_a", "block_b", "block_c"):
            setattr(s, k, getattr(p, k))
    s.initialised = True

class Prefs(bpy.types.AddonPreferences):
    bl_idname = __name__
    data_version: bpy.props.EnumProperty(name="Minecraft", items=VERSIONS, default="3955")
    height: bpy.props.IntProperty(name="Height (blocks)", default=40, min=2, max=384)
    block_a: bpy.props.EnumProperty(name="Gradient Bottom", items=ITEMS, default="deepslate")
    block_b: bpy.props.EnumProperty(name="Gradient Middle", items=ITEMS, default="stone")
    block_c: bpy.props.EnumProperty(name="Gradient Top", items=ITEMS, default="snow_block")
    colour: bpy.props.FloatVectorProperty(name="Brush Outline", subtype="COLOR", size=4,
                                          default=(1, 0.8, 0.1, 1), min=0, max=1)
    folder: bpy.props.StringProperty(name="Export Folder", subtype="DIR_PATH")
    def draw(self, context):
        self.layout.label(text="Defaults for new projects")
        for k in ("data_version", "height", "block_a", "block_b", "block_c", "colour", "folder"):
            self.layout.prop(self, k)

class Reset(bpy.types.Operator):
    bl_idname = "blockbrush.reset"
    bl_label = "Reset Settings"
    bl_description = "Restore settings to defaults. Keeps the model and hand edits"
    bl_options = {"UNDO"}
    def execute(self, context):
        s = context.scene.blockbrush
        for k in type(s).__annotations__:
            if k not in {"source", "edits", "initialised", "tex"}:
                s.property_unset(k)
        apply_defaults(s)
        schedule()
        return {"FINISHED"}

class LoadJar(bpy.types.Operator):
    bl_idname = "blockbrush.load_jar"
    bl_label = "Load Textures from .jar"
    bl_description = "Pick your Minecraft version .jar for accurate block colours"
    bl_options = {"UNDO"}
    filepath: bpy.props.StringProperty(subtype="FILE_PATH")
    filter_glob: bpy.props.StringProperty(default="*.jar", options={"HIDDEN"})
    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}
    def execute(self, context):
        try:
            found = read_jar(self.filepath)
        except (OSError, zipfile.BadZipFile, RuntimeError) as e:
            self.report({"ERROR"}, f"Could not read the .jar: {e}")
            return {"CANCELLED"}
        if not found:
            self.report({"ERROR"}, "No block textures in that file")
            return {"CANCELLED"}
        context.scene.blockbrush.tex = json.dumps(found)
        for name in found:
            mat = bpy.data.materials.get("BB_" + name)
            if mat:
                bpy.data.materials.remove(mat)
        _cache["cells"] = {}
        rebuild(context.scene, context.evaluated_depsgraph_get())
        self.report({"INFO"}, f"Loaded {len(found)} of {len(BLOCKS)} block textures")
        return {"FINISHED"}

def tree_picked(self, context):
    self.tree_height, self.tree_width = TREES[self.tree_type][2:]

class Terrain(bpy.types.Operator):
    bl_idname = "blockbrush.terrain"
    bl_label = "Create Mountain Terrain"
    bl_description = "New landscape mesh. You can sculpt it afterwards. Clears hand edits"
    bl_options = {"UNDO"}
    def execute(self, context):
        s = context.scene.blockbrush
        s.initialised = True
        n, unit = s.terrain_size, 0.1
        rng = random.Random(s.terrain_seed)
        shift = Vector((rng.uniform(-500, 500), rng.uniform(-500, 500), 0))
        verts = []
        for j in range(n + 1):
            for i in range(n + 1):
                u, v = i / n - 0.5, j / n - 0.5
                f = noise.fractal(Vector((u * 2, v * 2, 0)) + shift, 1.4 - s.roughness, 2.0, 4)
                edge = max(0.0, 1 - (2 * max(abs(u), abs(v))) ** 3)
                h = max(0.0, 0.45 + f * 0.55) ** 1.6 * edge
                verts.append((u * n * unit, v * n * unit, min(h, 1.3) * s.terrain_height * unit))
        w = n + 1
        grid = np.array([v[2] for v in verts]).reshape(w, w)
        for _ in range(s.smoothing):
            p = np.pad(grid, 1, mode="edge")
            grid = (4 * grid + p[:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, :-2] + p[1:-1, 2:]) / 8
        verts = [(x, y, float(z)) for (x, y, _), z in zip(verts, grid.ravel())]
        faces = [(j*w+i, j*w+i+1, (j+1)*w+i+1, (j+1)*w+i) for j in range(n) for i in range(n)]
        me = bpy.data.meshes.new("Mountain")
        me.from_pydata(verts, [], faces)
        ob = bpy.data.objects.new("Mountain", me)
        context.scene.collection.objects.link(ob)
        ob.display_type = "WIRE"
        s.edits = ""
        s.size, s.colour_mode, s.fill, s.source = unit, "TERRAIN", "SHELL", ob
        rebuild(context.scene, context.evaluated_depsgraph_get())
        return {"FINISHED"}

class Forest(bpy.types.Operator):
    bl_idname = "blockbrush.forest"
    bl_label = "Scatter Trees"
    bl_description = "Plant the selected tree across all grass. Uses the tree settings"
    bl_options = {"UNDO"}
    def execute(self, context):
        s = context.scene.blockbrush
        rebuild(context.scene, context.evaluated_depsgraph_get())
        cells, edits = _cache["cells"], load_edits(s)
        ground = [c for c, b in cells.items() if b == "grass_block" and (c[0], c[1], c[2] + 1) not in cells]
        rng = random.Random(s.seed)
        rng.shuffle(ground)
        placed, gap = [], s.spacing
        chosen, sizes = s.tree_type, (s.tree_height, s.tree_width)
        heights = [c[2] for c in ground] or [0]
        low, span = min(heights), max(1, max(heights) - min(heights))
        for x, y, z in ground:
            if len(placed) >= s.tree_count:
                break
            if all((x - a) ** 2 + (y - b) ** 2 >= gap * gap for a, b, _ in placed):
                placed.append((x, y, z))
                if s.mixed:  # assigning the type also loads its default size
                    s.tree_type = "spruce" if (z - low) / span > 0.45 else rng.choice(("oak", "oak", "birch"))
                for c, block in tree(s, (x, y, z + 1)).items():
                    if c not in cells:
                        edits[c] = block
        for x, y, z in ground[:int(len(ground) * s.flowers)]:
            c = (x, y, z + 1)
            if c not in cells and c not in edits:
                edits[c] = rng.choice(("poppy", "dandelion"))
        if s.mixed:
            s.tree_type = chosen
            s.tree_height, s.tree_width = sizes
        save_edits(s, edits)
        draw_blocks(context.scene, compose(_cache["base"], edits))
        self.report({"INFO"}, f"Planted {len(placed)} trees")
        return {"FINISHED"}

class Settings(bpy.types.PropertyGroup):
    terrain_size: bpy.props.IntProperty(name="Width (blocks)", default=96, min=32, max=256)
    terrain_height: bpy.props.IntProperty(name="Peak Height", default=56, min=8, max=128)
    roughness: bpy.props.FloatProperty(name="Roughness", default=0.35, min=0.1, max=0.9)
    terrain_seed: bpy.props.IntProperty(name="Terrain Seed", default=1)
    snow_line: bpy.props.FloatProperty(name="Snow Line", default=0.65, min=0, max=1.1, update=changed,
        description="Share of the height where snow starts. 1.1 means none")
    cliff: bpy.props.IntProperty(name="Cliff Steepness", default=2, min=1, max=8, update=changed,
        description="Height step between neighbours that turns into bare rock")
    water_level: bpy.props.IntProperty(name="Water Level", default=4, min=0, max=64, update=changed,
        description="Blocks of water above the lowest point. 0 for none")
    rock_block: bpy.props.EnumProperty(name="Rock", items=ITEMS, default="stone", update=changed)
    mixed: bpy.props.BoolProperty(name="Mixed Forest", default=True,
        description="Oak and birch low down, spruce higher up")
    smoothing: bpy.props.IntProperty(name="Smoothing", default=3, min=0, max=10)
    tree_count: bpy.props.IntProperty(name="Tree Count", default=60, min=1, max=500)
    spacing: bpy.props.IntProperty(name="Spacing", default=6, min=2, max=30)
    flowers: bpy.props.FloatProperty(name="Flowers", default=0.02, min=0, max=0.3)
    detail: bpy.props.BoolProperty(name="Detailed (Slabs and Stairs)", update=changed)
    colour_mode: bpy.props.EnumProperty(name="Colour From", items=[("GRADIENT", "Gradient", ""),
        ("MODEL", "Model", "Texture, vertex paint or material colour"),
        ("TERRAIN", "Terrain", "Grass, rock, snow and water")], update=changed)
    palette: bpy.props.EnumProperty(name="Palette", items=[("ALL", "All Blocks", ""), ("concrete", "Concrete", ""),
        ("wool", "Wool", ""), ("terracotta", "Terracotta", "")], update=changed)
    no_falling: bpy.props.BoolProperty(name="Skip Falling Blocks", default=True, update=changed)
    colour_dither: bpy.props.FloatProperty(name="Colour Dither", default=0, min=0, max=1, update=changed)
    tex: bpy.props.StringProperty(options={"HIDDEN"})
    initialised: bpy.props.BoolProperty()
    fill: bpy.props.EnumProperty(name="Fill", items=[("SHELL", "Shell", "Surface only"),
        ("SOLID", "Solid", "Fill closed models")], update=changed)
    axis: bpy.props.EnumProperty(name="Direction", items=[("Z", "Up", ""), ("X", "Side (X)", ""),
        ("Y", "Front (Y)", ""), ("RADIAL", "Radial", "From the centre outwards"),
        ("RING", "Cylinder", "Outwards from the vertical axis")], update=changed)
    reverse: bpy.props.BoolProperty(name="Reverse", update=changed)
    noise_seed: bpy.props.IntProperty(name="Noise Seed", update=changed)
    shape: bpy.props.EnumProperty(name="Shape", items=[("SPHERE", "Sphere", ""), ("CUBE", "Cube", ""),
        ("DISC", "Flat Disc", "")])
    density: bpy.props.FloatProperty(name="Density", default=1, min=0.05, max=1,
        description="Share of blocks each dab affects")
    mirror: bpy.props.BoolProperty(name="Mirror X", description="Paint both sides at once")
    use_mask: bpy.props.BoolProperty(name="Only Affect", description="Paint or erase one block type only")
    mask_block: bpy.props.EnumProperty(name="Mask Block", items=ITEMS, default="stone")
    leaf_density: bpy.props.FloatProperty(name="Edge Leaf Density", default=0.6, min=0, max=1)
    trunk_block: bpy.props.EnumProperty(name="Trunk", items=AUTO)
    leaf_block: bpy.props.EnumProperty(name="Leaves", items=AUTO)
    rotate: bpy.props.EnumProperty(name="Rotate", items=[("0", "0°", ""), ("1", "90°", ""),
        ("2", "180°", ""), ("3", "270°", "")])
    flip: bpy.props.BoolProperty(name="Mirror Export")
    source: bpy.props.PointerProperty(name="Model", description="Mesh to turn into blocks", type=bpy.types.Object, update=changed,
        poll=lambda self, o: o.type == "MESH" and not o.get("blockbrush"))
    size: bpy.props.FloatProperty(name="Block Size", description="Smaller gives more detail and more blocks", default=0.1, min=0.001, precision=4, update=changed)
    height: bpy.props.IntProperty(name="Height (blocks)", description="Target height for Fit to Height", default=40, min=2, max=384)
    edits: bpy.props.StringProperty(options={"HIDDEN"})
    tool: bpy.props.EnumProperty(name="Brush", items=[(i, n, d) for i, n, d in (
        ("PAINT", "Paint", "Recolour blocks"), ("MIX", "Mix", "Random mix of the gradient blocks"),
        ("GRADIENT", "Gradient", "Drag from the first gradient block to the last"),
        ("ADD", "Add", "Place blocks"), ("ERASE", "Erase", "Remove blocks"),
        ("RESTORE", "Restore", "Undo hand edits under the brush"), ("TREE", "Tree", "Click to plant"))])
    brush_block: bpy.props.EnumProperty(name="Block", items=ITEMS, default="moss_block")
    radius: bpy.props.IntProperty(name="Brush Size", description="Brush radius in blocks", default=2, min=1, max=10)
    tree_type: bpy.props.EnumProperty(name="Tree", items=[(t, t.replace("_", " ").title(), "") for t in TREES],
        update=tree_picked)
    branches: bpy.props.IntProperty(name="Branches", default=5, min=0, max=12)
    thickness: bpy.props.IntProperty(name="Trunk Thickness", default=1, min=1, max=3)
    branch_levels: bpy.props.IntProperty(name="Branch Splits", default=1, min=1, max=3,
        description="2 or more: branches fork again")
    branch_length: bpy.props.FloatProperty(name="Branch Length", default=0.8, min=0.2, max=2)
    branch_angle: bpy.props.FloatProperty(name="Branch Angle", default=30, min=-30, max=80,
        description="Degrees above horizontal")
    branch_start: bpy.props.FloatProperty(name="Branch Start", default=0.5, min=0.1, max=0.9,
        description="How far up the trunk branches begin")
    curve: bpy.props.FloatProperty(name="Branch Curve", default=0.3, min=0, max=1)
    taper: bpy.props.FloatProperty(name="Trunk Taper", default=0.5, min=0, max=1,
        description="Needs Trunk Thickness above 1")
    clump: bpy.props.FloatProperty(name="Leaf Clump Size", default=0.5, min=0.2, max=1)
    canopy_height: bpy.props.FloatProperty(name="Canopy Height", default=0.7, min=0.2, max=1.5)
    lean: bpy.props.FloatProperty(name="Lean", default=0, min=0, max=0.6)
    roots: bpy.props.IntProperty(name="Root Length", default=0, min=0, max=6)
    variation: bpy.props.IntProperty(name="Height Variation", default=1, min=0, max=6)
    tree_height: bpy.props.IntProperty(name="Trunk Height", default=7, min=3, max=30)
    tree_width: bpy.props.IntProperty(name="Canopy Radius", default=3, min=1, max=10)
    seed: bpy.props.IntProperty(name="Seed", description="Change for differently shaped trees", default=1)
    live: bpy.props.BoolProperty(name="Live", description="Update the blocks when the model changes", default=True, update=changed)
    stops: bpy.props.IntProperty(name="Gradient Blocks", description="How many blocks the height gradient uses", default=3, min=1, max=5, update=changed)
    block_a: bpy.props.EnumProperty(name="Block 1", items=ITEMS, default="deepslate", update=changed)
    block_b: bpy.props.EnumProperty(name="Block 2", items=ITEMS, default="stone", update=changed)
    block_c: bpy.props.EnumProperty(name="Block 3", items=ITEMS, default="snow_block", update=changed)
    block_d: bpy.props.EnumProperty(name="Block 4", items=ITEMS, default="white_concrete", update=changed)
    block_e: bpy.props.EnumProperty(name="Block 5", items=ITEMS, default="quartz_block", update=changed)
    dither: bpy.props.FloatProperty(name="Dither", description="Blend the borders between gradient blocks", default=0.8, min=0, max=1, update=changed)
    data_version: bpy.props.EnumProperty(name="Minecraft", items=VERSIONS, default="3955",
        description="Java Edition version you will paste into")

class Convert(bpy.types.Operator):
    bl_idname = "blockbrush.convert"
    bl_label = "Convert Selected"
    def execute(self, context):
        o = context.active_object
        s = context.scene.blockbrush
        if not s.initialised:
            apply_defaults(s)
        if o and o.type == "MESH" and not o.get("blockbrush"):
            s.source = o
            o.display_type = "WIRE"
        if not s.source:
            self.report({"ERROR"}, "Select a mesh first")
            return {"CANCELLED"}
        try:
            rebuild(context.scene, context.evaluated_depsgraph_get())
        except ValueError as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        return {"FINISHED"}

class Export(bpy.types.Operator, ExportHelper):
    bl_idname = "blockbrush.export"
    bl_label = "Export .schem"
    filename_ext = ".schem"
    def invoke(self, context, event):
        p = prefs()
        if p and p.folder:
            self.filepath = os.path.join(bpy.path.abspath(p.folder), "build.schem")
        return ExportHelper.invoke(self, context, event)
    def execute(self, context):
        s = context.scene.blockbrush
        try:
            cells = compose(generate(s, context.evaluated_depsgraph_get()), load_edits(s))
            if not cells:
                raise ValueError("Nothing to export")
            write_schem(self.filepath, orient(cells, s.rotate, s.flip), int(s.data_version))
        except ValueError as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        self.report({"INFO"}, f"Exported {len(cells)} blocks")
        return {"FINISHED"}

class Base:
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "BlockBrush"

class Panel(Base, bpy.types.Panel):
    bl_label = "BlockBrush"
    bl_idname = "VIEW3D_PT_blockbrush"
    def draw(self, context):
        s, c = context.scene.blockbrush, self.layout.column()
        c.prop(s, "source")
        row = c.row()
        row.scale_y = 1.5
        row.operator("blockbrush.convert", text="Update Blocks" if s.source else "Convert Selected", icon="MESH_CUBE")
        row = c.row(align=True)
        row.prop(s, "height")
        row.operator("blockbrush.fit", text="Fit")
        c.prop(s, "size")
        c.row().prop(s, "fill", expand=True)
        c.prop(s, "detail")
        c.prop(s, "live", text="Live Update")
        c.operator("blockbrush.reset", icon="LOOP_BACK")

class Child(Base):
    bl_parent_id = "VIEW3D_PT_blockbrush"

class BrushPanel(Child, bpy.types.Panel):
    bl_label = "Brushes"
    bl_idname = "VIEW3D_PT_bb_brush"
    def draw(self, context):
        s, c = context.scene.blockbrush, self.layout.column()
        c.grid_flow(columns=2, even_columns=True, align=True, row_major=True).prop(s, "tool", expand=True)
        if s.tool == "TREE":
            for p in ("tree_type", "tree_height", "tree_width", "variation", "branches", "branch_levels", "branch_length", "branch_angle",
                      "branch_start", "curve", "clump", "canopy_height", "thickness", "taper",
                      "lean", "roots", "leaf_density",
                      "trunk_block", "leaf_block", "seed"):
                c.prop(s, p)
        else:
            if s.tool in {"PAINT", "ADD"}:
                c.prop(s, "brush_block")
            c.prop(s, "radius")
            c.prop(s, "shape")
            c.prop(s, "density", slider=True)
            c.prop(s, "use_mask")
            if s.use_mask:
                c.prop(s, "mask_block", text="")
        c.prop(s, "mirror")
        row = c.row()
        row.scale_y = 1.5
        row.enabled = not RUNNING["brush"]
        row.operator("blockbrush.brush", icon="BRUSH_DATA",
                     text="Painting (Esc to stop)" if RUNNING["brush"] else "Start Painting")
        c.operator("blockbrush.clear", icon="TRASH")

class ColourPanel(Child, bpy.types.Panel):
    bl_label = "Colour"
    bl_idname = "VIEW3D_PT_bb_colour"
    def draw(self, context):
        s, c = context.scene.blockbrush, self.layout.column()
        c.row().prop(s, "colour_mode", expand=True)
        if s.colour_mode == "MODEL":
            for p in ("palette", "no_falling"):
                c.prop(s, p)
            c.prop(s, "colour_dither", slider=True)
            c.label(text="Textures loaded" if s.tex else "Using approximate colours")
            c.operator("blockbrush.load_jar", icon="TEXTURE")
        elif s.colour_mode == "TERRAIN":
            for p in ("snow_line", "cliff", "water_level", "rock_block"):
                c.prop(s, p)

class LandscapePanel(Child, bpy.types.Panel):
    bl_label = "Landscape"
    bl_idname = "VIEW3D_PT_bb_land"
    def draw(self, context):
        s, c = context.scene.blockbrush, self.layout.column()
        for p in ("terrain_size", "terrain_height", "roughness", "smoothing", "terrain_seed"):
            c.prop(s, p)
        c.operator("blockbrush.terrain", icon="RNDCURVE")
        c.separator()
        for p in ("mixed", "tree_type", "tree_count", "spacing", "flowers"):
            c.prop(s, p)
        c.operator("blockbrush.forest", icon="OUTLINER_OB_FORCE_FIELD")

class GradientPanel(Child, bpy.types.Panel):
    bl_label = "Gradient"
    bl_idname = "VIEW3D_PT_bb_gradient"
    def draw(self, context):
        s, c = context.scene.blockbrush, self.layout.column()
        c.operator_menu_enum("blockbrush.preset", "name", text="Presets", icon="PRESET")
        c.prop(s, "stops")
        for p in "abcde"[:s.stops]:
            c.prop(s, "block_" + p)
        c.prop(s, "dither", slider=True)
        for p in ("axis", "reverse", "noise_seed"):
            c.prop(s, p)

class ExportPanel(Child, bpy.types.Panel):
    bl_label = "Export"
    bl_idname = "VIEW3D_PT_bb_export"
    def draw(self, context):
        s, c = context.scene.blockbrush, self.layout.column()
        for p in ("data_version", "rotate", "flip"):
            c.prop(s, p)
        c.operator("blockbrush.export", icon="EXPORT")

class ListPanel(Child, bpy.types.Panel):
    bl_label = "Block List"
    bl_idname = "VIEW3D_PT_bb_list"
    bl_options = {"DEFAULT_CLOSED"}
    def draw(self, context):
        c, items = self.layout.column(), counts()
        c.label(text=f"{sum(n for _, n in items):,} blocks, {len(items)} types")
        for b, n in items[:12]:
            row = c.row()
            row.label(text=pretty(b))
            row.label(text=f"{n:,}")
        if len(items) > 12:
            c.label(text="Copy for the full list")
        c.operator("blockbrush.copy_list", icon="COPYDOWN")

CLASSES = (Settings, Convert, Export, Panel, BrushPanel, GradientPanel, ExportPanel, ListPanel,
           Brush, ClearEdits, FitHeight, Preset, CopyList, Prefs, Reset, ColourPanel, LoadJar,
           LandscapePanel, Terrain, Forest)

def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.Scene.blockbrush = bpy.props.PointerProperty(type=Settings)
    bpy.app.handlers.depsgraph_update_post.append(on_change)
    for h in (bpy.app.handlers.load_post, bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        h.append(on_reload)

def unregister():
    bpy.app.handlers.depsgraph_update_post.remove(on_change)
    for h in (bpy.app.handlers.load_post, bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        h.remove(on_reload)
    if bpy.app.timers.is_registered(tick):
        bpy.app.timers.unregister(tick)
    del bpy.types.Scene.blockbrush
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
