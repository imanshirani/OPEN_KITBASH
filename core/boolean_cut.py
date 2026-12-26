"""Build and apply editable cutter operands for 3ds Max's Boolean Modifier."""

import pymxs

from . import topology
from .surface_cut import _read_poly

rt = pymxs.runtime


def is_cutter(node):
    return (
        rt.superClassOf(node) == rt.GeometryClass
        and (node.name.casefold().startswith("okb_cutter")
             or str(rt.getUserProp(node, "OpenKitbashRole")).casefold() == "cutter")
    )


def mounting_volumes(nodes, frame):
    for node in nodes:
        faces = _read_poly(node, frame, True)
        if not faces:
            continue
        points = [corner.point for face in faces for corner in face.corners]
        span = max(max(p[i] for p in points) - min(p[i] for p in points) for i in (0, 1))
        epsilon = max(1e-6, span * 2e-6)
        try:
            patches, _ = topology._insert_patches(faces, epsilon)
        except ValueError:
            if len(nodes) == 1:
                raise
            continue
        for _, border in patches:
            footprint = [corner.point for corner in border]
            z = min(p[2] for p in footprint)
            low, high = z - span * 0.35, z + span * 0.15
            count = len(footprint)
            caps = topology.triangulate(footprint, epsilon)
            vertices = [(p[0], p[1], height) for height in (low, high) for p in footprint]
            triangles = [(c, b, a) for a, b, c in caps]
            triangles.extend((a + count, b + count, c + count) for a, b, c in caps)
            for a in range(count):
                b = (a + 1) % count
                triangles.extend(((a, b, b + count), (a, b + count, a + count)))
            yield vertices, triangles


def build_cutter(volume, frame, parent, name):
    vertices, triangles = volume
    node = rt.mesh(
        vertices=rt.Array(*(rt.Point3(*point) for point in vertices)),
        faces=rt.Array(*(rt.Point3(a + 1, b + 1, c + 1) for a, b, c in triangles)),
        name=name,
    )
    try:
        if rt.meshop.getOpenEdges(surface_snapshot(node)).numberSet:
            raise ValueError("The mounting border could not form a closed Cutter. Author a closed Cutter mesh for this asset.")
        node.transform = frame
        node.parent = parent
        node.renderable = False
        node.isHidden = True
        rt.setUserProp(node, "OpenKitbashRole", "Cutter")
    except Exception:
        rt.delete(node)
        raise
    return node


def surface_snapshot(target):
    if not rt.isValidNode(target):
        raise ValueError("Select a valid target mesh for Boolean Cut.")
    return rt.snapshotAsMesh(target)


def cut_option(snapshot):
    return "cookie" if rt.meshop.getOpenEdges(snapshot).numberSet else "none"


def apply_difference(target, cutters, option, name):
    if not cutters or any(not rt.isValidNode(node) for node in cutters):
        raise ValueError("The insert is missing its Cutter mesh.")
    mod = rt.BooleanMod()
    mod.name = name
    mod.useLiveReference = True
    mod.useOperandMaterial = False
    mod.displayType = 0
    rt.addModifier(target, mod)
    try:
        for cutter in cutters:
            if not mod.appendOperand(rt.name("single"), operandNode=cutter,
                                     operationType=rt.name("subtraction"), operationOption=rt.name(option)):
                raise RuntimeError(f"3ds Max rejected Cutter {cutter.name}.")
    except Exception:
        rt.deleteModifier(target, mod)
        raise
    return mod


def confirm_cut(target, before):
    after = surface_snapshot(target)
    if not after.numfaces:
        raise ValueError("The Cutter removed the entire target. Adjust placement or the Cutter dimensions.")
    if (after.numverts, after.numfaces) == (before.numverts, before.numfaces):
        if all(rt.distance(rt.getVert(before, i), rt.getVert(after, i)) <= 1e-6
               for i in range(1, before.numverts + 1)):
            raise ValueError("The Cutter did not change the target. Move it so its volume crosses the surface.")
