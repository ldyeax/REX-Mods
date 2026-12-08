"""Prepare a compact shadow mesh and tangent frames for a roster model."""
import math
import struct

import numpy as np

from Bake import VERTEX, mesh, texture


def clusters(keys):
    # Color indices in the display list follow their first occurrence.
    _, first, inverse = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    order = first.argsort()
    return first[order], order.argsort()[inverse.reshape(-1)]


def receiver_clusters(groups, extent, paired):
    # Both Bowser forms stay resident beside their full motion archive. Keep
    # lighting samples in the original geometry's bone and tangent frame.
    settings = [(12, 62, 100)] if not paired else [
        (5, 86, 127), (3, 100, 160), (2, 127, 192), (1, 160, 255), (0, 255, 255)
    ]
    for divisions, normal_step, tangent_step in settings:
        result = []
        for _, _, rows, _, points, _ in groups:
            keys = np.column_stack((rows["node"], rows["hand"], np.rint(points*(divisions/extent)),
                                    np.rint(rows["normal"]/normal_step),
                                    np.rint(rows["tangent"]/tangent_step))).astype("i4")
            result.append(clusters(keys))
        if not paired or sum(len(first) for first, _ in result) <= 900:
            break
    return result


def bake_global(folder, paired=False):
    paths = sorted(folder.glob("*.mesh"), key=lambda f: int(f.stem))
    transforms = np.fromfile(folder/"matrices", np.dtype([("node","<u4"),("m","<f4",(4,3))]))
    matrices = np.zeros((1+int(transforms["node"].max()),4,3))
    matrices[transforms["node"]] = transforms["m"]
    inverse = np.linalg.pinv(matrices[:,1:].transpose(0,2,1))
    largest = 1
    for p in paths:
        data = p.read_bytes()
        corners = np.frombuffer(data, VERTEX, struct.unpack_from("<I", data)[0], 16)
        valid = np.isfinite(corners["pos"]).all(axis=1) & (np.abs(corners["pos"]) <= 1e8).all(axis=1)
        if valid.any(): largest = max(largest, float(np.abs(corners["pos"][valid]).max()))
    precision = min(256, 2.0**math.floor(math.log2(32767/largest)))
    groups = [mesh(p, matrices, precision, inverse) for p in paths]
    world = np.concatenate([g[4] for g in groups])
    extent = max(.001, float(np.ptp(world, axis=0).max()))
    samples = []
    for path, group, (first, indices) in zip(paths, groups, receiver_clusters(groups, extent, paired)):
        rows = group[2]
        if len(first)>65535: raise ValueError("Vertex color index exceeds GX limits")
        indices.astype("<u2").tofile(path.with_suffix(".indices"))
        samples.append(rows[first].tobytes())
    vis = np.concatenate([np.full(len(g[4]),g[0]) for g in groups])
    cell = extent/12
    while True:
        first, vertex_ids = clusters(np.column_stack((vis, np.rint(world/cell))).astype("i4"))
        if len(first)<=(192 if paired else 768): break
        cell *= 1.4
    source = np.concatenate([g[2] for g in groups])[first]
    vertices = np.empty(len(first),dtype=[("node",">u2"),("p",">i2",3)])
    vertices["node"], vertices["p"] = source["node"], source["position"]
    offset = total = 0
    spans, triangles = [], []
    for group in groups:
        faces = vertex_ids[group[5]+offset]
        sorted_faces = np.sort(faces,axis=1)
        good = np.all(np.diff(sorted_faces,axis=1)!=0, axis=1)
        _, unique = np.unique(sorted_faces[good],axis=0,return_index=True)
        kept = faces[good][np.sort(unique)]
        triangles.append(kept.astype(">u2").tobytes())
        spans.append((total,len(kept)))
        total += len(kept)
        offset += len(group[4])
    table_end = 44+16*len(groups)
    vertex_offset = table_end+sum(map(len,samples))
    triangle_offset = vertex_offset+vertices.nbytes
    size = triangle_offset+6*total
    bank = sum((len(s)//4+31)&~31 for s in samples)
    light_set, = (folder/"light-set").read_bytes()
    body = bytearray(struct.pack(">4s4H7I", b"RXL4", len(groups),len(vertices),total,light_set,
                                 vertex_offset,triangle_offset,size,size,bank,0,0))
    offset = table_end
    for g,s,span in zip(groups,samples,spans):
        body += struct.pack(">4HI2H", 0,g[0],len(s)//16,g[1],offset,*span)
        offset += len(s)
    body += struct.pack(">f",1/precision)+b"".join(samples)+vertices.tobytes()+b"".join(triangles)
    assert len(body)==size
    height = 4*((size+2047)//2048)
    if height>1024: raise ValueError("Shadow rig exceeds GX texture capacity")
    (folder/"rig.bin").write_bytes(texture("RexLightRig",512,height,1,body.ljust(height*512,b"\0")))
