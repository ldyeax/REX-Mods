"""Bake tangent frames, a skinned shadow mesh and three-basis GX normal maps."""
import os
from pathlib import Path
import struct
import subprocess

import numpy as np

FFMPEG = os.environ.get("FFMPEG", "ffmpeg")
BASIS = np.array([[np.sqrt(2/3), 0, np.sqrt(1/3)],
                  [-np.sqrt(1/6), np.sqrt(.5), np.sqrt(1/3)],
                  [-np.sqrt(1/6), -np.sqrt(.5), np.sqrt(1/3)]])
RECEIVER = np.dtype([("node", ">u2"), ("position", ">i2", 3), ("normal", "i1", 3),
                     ("hand", "i1"), ("tangent", "i1", 3), ("pad", "i1")])


def unit(x):
    return x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-10)


def texture(name, width, height, fmt, pixels):
    size = 64 + len(pixels)
    header = struct.pack(">4s6I2H2I", b"TEX0", size, 1, 0, 64, size+4, 0, width, height, fmt, 1)
    label = name.encode("ascii")
    return header.ljust(64, b"\0") + pixels + struct.pack(">I", len(label)) + label + b"\0"


def normal_map(diffuse, supplied, strength):
    """Convert a tangent-space normal to squared directional basis weights."""
    source = supplied if supplied and supplied.is_file() else diffuse
    width, height = struct.unpack_from(">II", source.read_bytes(), 16)
    ratio = min(1, 128 / max(width, height))
    w, h = [max(4, round(n*ratio/4)*4) for n in (width, height)]
    data = subprocess.check_output([FFMPEG, "-loglevel", "error", "-i", source,
                                    "-vf", f"scale={w}:{h}:flags=area", "-f", "rawvideo", "-pix_fmt", "rgba", "-"])
    rgba = np.frombuffer(data, "u1").reshape(h, w, 4) / 255
    if source != diffuse:
        normals = rgba[:, :, :3] * 2 - 1
        normals[:, :, 1] *= -1  # artist maps use +green up, GX texture V increases down
    else:
        heightfield = rgba[:, :, :3] @ [.2126, .7152, .0722]
        # Clamp at island borders and suppress slopes into transparent pixels.
        dy, dx = np.gradient(heightfield)
        mask = np.pad(rgba[:, :, 3], 1, mode="edge")
        opacity = np.minimum.reduce([mask[1:-1, :-2], mask[1:-1, 2:], mask[:-2, 1:-1], mask[2:, 1:-1]])
        normals = np.stack((-dx * strength * opacity, -dy * strength * opacity, np.ones_like(dx)), axis=-1)
    weights = np.maximum(unit(normals) @ BASIS.T, 0) ** 2
    weights /= np.maximum(weights.sum(axis=-1, keepdims=True), 1e-10)
    r, g, b = np.moveaxis(np.rint(weights * [31, 63, 31]).astype("u2"), -1, 0)
    tiled = ((r << 11) | (g << 5) | b).reshape(h//4, 4, w//4, 4).transpose(0, 2, 1, 3)
    name = "RXN_" + diffuse.stem
    diffuse.with_name(name + ".tex0").write_bytes(texture(name, w, h, 4, tiled.astype(">u2").tobytes()))


VERTEX = np.dtype([("node", "<u4"), ("pos", "<f4", 3), ("normal", "<f4", 3), ("uv", "<f4", 2)])


def mesh(path, matrices, precision=256, inverse=None):
    buf = path.read_bytes()
    count, indices, vis, default = struct.unpack_from("<4I", buf)
    a = np.frombuffer(buf, VERTEX, count, 16)
    tri = np.frombuffer(buf, "<u4", indices, 16 + count*VERTEX.itemsize).reshape(-1, 3)
    if inverse is not None:
        # Some imports contain unused strip corners with damaged coordinates.
        # They must not expand the shadow bounds or corrupt other receivers.
        a = a.copy()
        for field in ("pos", "normal", "uv"):
            bad = (~np.isfinite(a[field]) | (np.abs(a[field]) > 1e8)).any(axis=1)
            if field == "pos" and bad.any(): tri = tri[~bad[tri].any(axis=1)]
            a[field][bad] = (0,0,1) if field=="normal" else 0
    m = matrices[a["node"]]
    world = np.einsum("ni,nij->nj", a["pos"], m[:, 1:]) + m[:, 0]
    normal = unit(np.einsum("ni,nij->nj", a["normal"], m[:, 1:]))
    dp = world[tri[:, 1:]] - world[tri[:, :1]]
    uv = a["uv"][tri[:, 1:]] - a["uv"][tri[:, :1]]
    det = uv[:, 0, 0]*uv[:, 1, 1] - uv[:, 0, 1]*uv[:, 1, 0]
    inv = np.divide(1, det, out=np.zeros_like(det), where=abs(det)>1e-9)[:, None]
    tangent = (dp[:, 0]*uv[:, 1, 1, None] - dp[:, 1]*uv[:, 0, 1, None])*inv
    bitangent = (dp[:, 1]*uv[:, 0, 0, None] - dp[:, 0]*uv[:, 1, 0, None])*inv
    t, b = np.zeros_like(world), np.zeros_like(world)
    for col in tri.T:
        np.add.at(t, col, unit(tangent))
        np.add.at(b, col, unit(bitangent))
    t -= normal * np.sum(normal*t, axis=1, keepdims=True)
    bad = np.linalg.norm(t, axis=1)<1e-6
    axis = np.eye(3)[np.argmin(abs(normal[bad]), axis=1)]
    t[bad] = np.cross(axis, normal[bad])
    t = unit(t)
    hand = np.where(np.sum(np.cross(normal, t)*b, axis=1)<0, -1, 1)
    inv_m = np.linalg.inv(m[:,1:].transpose(0,2,1)) if inverse is None else inverse[a["node"]]
    local_t = unit(np.einsum("nij,nj->ni", inv_m, t))
    qpos = np.rint(a["pos"]*precision)
    if (abs(qpos)>32767).any(): raise ValueError(f"Position outside s8.8 range in {path}")
    rows = np.zeros(count, dtype=RECEIVER)
    rows["node"], rows["position"], rows["hand"] = a["node"], qpos, hand
    rows["normal"] = np.rint(unit(a["normal"])*127)
    rows["tangent"] = np.rint(local_t*127)
    return vis, default, rows, a, world, tri


def receiver_colors(path, rows, world, extent):
    # Nearby corners with similar tangent frames can share irradiance. Keep
    # different animation matrices and mirrored UV orientations independent.
    features = np.column_stack((world*(22/extent), rows["normal"]*(3./127), rows["tangent"]*(2./127)))
    partitions = {}
    for i, key in enumerate(zip(rows["node"], rows["hand"])):
        partitions.setdefault(key, []).append(i)
    pending = [np.array(ids) for ids in partitions.values()]
    representative = np.empty(len(rows), dtype=np.intp)
    while pending:
        ids = pending.pop()
        values = features[ids]
        span = np.ptp(values, axis=0)
        axis = np.argmax(span)
        if span[axis] <= 1:
            distance = np.sum((values-values.mean(axis=0))**2, axis=1)
            representative[ids] = ids[np.argmin(distance)]
        else:
            column = values[:, axis]
            left = column < (column.min()+column.max())*.5
            pending.extend((ids[left], ids[~left]))
    order = list(dict.fromkeys(representative))
    if len(order) > 65535:
        raise ValueError(f"Too many GX color entries in {path}")
    indices = np.empty(len(rows), dtype="<u2")
    indices[order] = np.arange(len(order))
    indices[representative].tofile(path.with_suffix(".indices"))
    return rows[order].tobytes()


def bake(folder, strength, normals=None, flame_radius=None):
    flame = b""
    if flame_radius is not None:
        if not np.isfinite(flame_radius) or flame_radius <= 0:
            raise ValueError("Flame radius must be finite and positive")
        node = int((folder / "flame-node").read_text())
        flame = struct.pack(">HHf", node, 0, flame_radius)
    for path in folder.glob("*.png"):
        normal_map(path, normals / path.name if normals else None, strength)
    fmt = np.dtype([("node","<u4"), ("matrix","<f4",(4,3))])
    transforms = np.fromfile(folder/"matrices", fmt)
    matrices = np.zeros((int(transforms["node"].max())+1,4,3))
    matrices[transforms["node"]] = transforms["matrix"]
    paths = sorted(folder.glob("*.mesh"), key=lambda p:int(p.stem))
    groups = [mesh(p, matrices) for p in paths]
    bounds = np.concatenate([g[4] for g in groups])
    extent = max(np.ptp(bounds, axis=0))
    if extent <= 0:
        raise ValueError("The selected meshes have zero extent")
    groups = [(vis, default, receiver_colors(p, rows, world, extent), a, world, faces)
              for p, (vis, default, rows, a, world, faces) in zip(paths, groups)]
    cell = extent/14
    while True:
        vertices, lookup, triangles, spans = [], {}, [], []
        for vis, _, _, a, world, faces in groups:
            ids = []
            for p, record in zip(np.floor(world/cell+.5).astype(int), a):
                key = (vis, *p)
                if key not in lookup:
                    lookup[key] = len(vertices)
                    vertices.append(struct.pack(">H3h", int(record["node"]), *map(int,np.rint(record["pos"]*256))))
                ids.append(lookup[key])
            start = len(triangles)
            unique = set()
            for v in np.asarray(ids)[faces]:
                if len(set(v)) < 3: continue
                key = tuple(sorted(v))
                if key not in unique:
                    triangles.append(struct.pack(">3H", *v)); unique.add(key)
            spans.append((start, len(triangles)-start))
        if len(vertices) <= 1024: break
        cell *= 1.2
    start = 40 + 16*len(groups) + len(flame)
    vstart = start + sum(len(g[2]) for g in groups)
    tstart = vstart + 8*len(vertices)
    stream = (tstart+6*len(triangles)+31) & ~31
    bank = sum(((len(g[2])//4+31) & ~31) for g in groups)
    if stream + 4*bank > 512*1024:
        bank = 0
    light_set, = (folder / "light-set").read_bytes()
    data = bytearray(struct.pack(">4s4H7I", b"RXL3" if flame else b"RXL2", len(groups), len(vertices), len(triangles), light_set,
                                 vstart, tstart, stream+4*bank, stream, bank, 0, 0))
    for (vis, default, rows, *_), (first, n) in zip(groups, spans):
        data += struct.pack(">4HI2H", 0, vis, len(rows)//16, default, start, first, n)
        start += len(rows)
    data += flame + b"".join(g[2] for g in groups) + b"".join(vertices) + b"".join(triangles)
    data.extend(bytes(stream+4*bank-len(data)))
    height = (len(data)+2047)//2048*4
    if height > 1024: raise ValueError("Light rig exceeds TEX0 capacity")
    (folder/"rig.bin").write_bytes(texture("RexLightRig", 512, height, 1, data.ljust(512*height,b"\0")))
    print(f"{folder.name}: {len(groups)} meshes, {len(vertices)} shadow vertices, {len(triangles)} shadow triangles", flush=True)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--strength", type=float, default=3.4)
    parser.add_argument("--normals", type=Path, help="artist tangent normal PNGs named after the diffuse textures")
    parser.add_argument("--flame-radius", type=float, help="use the emitter node recorded by the model extractor")
    args = parser.parse_args()
    bake(args.directory, args.strength, args.normals, args.flame_radius)
