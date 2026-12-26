"""Read and write Editable Poly geometry for the surface cut operation."""

from collections import defaultdict
from dataclasses import replace

import pymxs

from . import topology

rt = pymxs.runtime
_read_native_poly = None


def _tuple(p):
    return p.x, p.y, p.z


def _read_poly(node, frame, source):
    global _read_native_poly
    temporary = None
    try:
        if rt.classOf(node) != rt.Editable_Poly or len(node.modifiers):
            temporary = rt.copy(node)
            rt.convertToPoly(temporary)
            node = temporary
        poly = node.baseObject
        to_frame = node.objectTransform * rt.inverse(frame)
        if _read_native_poly is None:
            _read_native_poly = rt.execute("""
                fn mabOpenKitbashReadPoly poly tm =
                (
                    local faceCount = polyop.getNumFaces poly
                    local faceAttributes = for i = 1 to faceCount collect
                        #((polyop.getFaceMatID poly i), (polyop.getFaceSmoothGroup poly i))
                    local channels = for channel = 0 to ((polyop.getNumMaps poly) - 1)
                        where (polyop.getMapSupport poly channel) collect
                    (
                        local uvCount = polyop.getNumMapVerts poly channel
                        local values = for i = 1 to uvCount collect (polyop.getMapVert poly channel i)
                        local mapping = for i = 1 to faceCount collect (polyop.getMapFace poly channel i)
                        #(channel, values, mapping)
                    )
                    #((for point in (polyop.getVerts poly #all) collect (point * tm)),
                      (polyop.getFacesVerts poly #all), channels, faceAttributes)
                )
            """)
        points, face_vertices, native_maps, attributes = _read_native_poly(poly, to_frame)
        vertices = [_tuple(p) for p in points]
        channels = [(channel, [_tuple(value) for value in values], [tuple(row) for row in mapping])
                    for channel, values, mapping in native_maps]
        mirrored = rt.dot(rt.cross(to_frame.row1, to_frame.row2), to_frame.row3) < 0
        result = []
        for index, (face, (material, smoothing)) in enumerate(zip(face_vertices, attributes, strict=True)):
            corners = []
            for corner_index, vertex in enumerate(face):
                corner_maps = {}
                for channel, values, mapping in channels:
                    uv = mapping[index]
                    if len(uv) > corner_index and 0 < uv[corner_index] <= len(values):
                        map_index = uv[corner_index]
                        corner_maps[channel] = ((source, map_index), values[map_index - 1])
                corners.append(topology.Corner((source, vertex), vertices[vertex - 1], corner_maps))
            if mirrored:
                corners.reverse()
            result.append(topology.Face(tuple(corners), material, smoothing, source))
        return result
    finally:
        if temporary is not None and rt.isValidNode(temporary):
            rt.delete(temporary)


def _material_for_id(material, index):
    if material is None or rt.classOf(material) != rt.MultiMaterial:
        return material
    return next((sub for identifier, sub in zip(material.materialIDList, material.materialList)
                 if identifier == index), None)


def _materials(target, insert, faces):
    used = {face.material for face in faces if not face.source}
    target_material, insert_material = target.material, insert.material
    if target_material == insert_material and (
        target_material is None and target.wirecolor == insert.wirecolor
        or target_material is not None and rt.classOf(target_material) != rt.MultiMaterial
    ):
        return target_material, {}

    fallback_materials = {}

    def material_for(node, face_id):
        material = _material_for_id(node.material, face_id)
        if material is not None and rt.superClassOf(material) == rt.Material:
            return material
        color = node.wirecolor
        key = color.r, color.g, color.b
        if key not in fallback_materials:
            fallback_materials[key] = rt.standardMaterial(name=f"{node.name} Object Color", diffuse=color)
        return fallback_materials[key]

    slots = {i: material_for(target, i) for i in sorted(used)}
    remap = {}
    next_id = max(used, default=0) + 1
    for index in sorted({face.material for face in faces if face.source}):
        material = material_for(insert, index)
        match = next((i for i, item in slots.items() if item == material), None)
        if match is None:
            match = next_id
            next_id += 1
            slots[match] = material
        remap[index] = match

    combined = rt.MultiMaterial(name=f"{target.name} + {insert.name}", numsubs=len(slots))
    for index, (identifier, material) in enumerate(slots.items()):
        combined.materialIDList[index] = identifier
        combined.materialList[index] = material
    return combined, remap


def _write_maps(poly, faces, face_ids, reuse_host):
    ops = rt.polyop
    channels = {channel for face in faces for corner in face.corners for channel in corner.maps}
    if channels and max(channels) >= ops.getNumMaps(poly):
        ops.setNumMaps(poly, max(channels) + 1, keep=True)
    for channel in sorted(channels):
        lookup, values, map_faces = {}, [], []
        supported = ops.getMapSupport(poly, channel)
        existing = ops.getNumMapVerts(poly, channel) if reuse_host and supported else 0
        for face in faces:
            indices = []
            for corner in face.corners:
                key, value = corner.maps.get(channel, (("empty", face.source), (0, 0, 0)))
                if (existing and key is not None and key[0] is False
                        and 0 < key[1] <= existing):
                    indices.append(key[1])
                    continue
                if key is None:
                    key = (face.source, corner.key, *(round(c, 6) for c in value))
                if key not in lookup:
                    values.append(value)
                    lookup[key] = existing + len(values)
                indices.append(lookup[key])
            map_faces.append(rt.Array(*indices))
        if not supported:
            ops.setMapSupport(poly, channel, True)
        if values:
            ops.setNumMapVerts(poly, channel, existing + len(values), keep=reuse_host)
        for index, value in enumerate(values, existing + 1):
            ops.setMapVert(poly, channel, index, rt.Point3(*value))
        for index, indices in zip(face_ids, map_faces, strict=True):
            ops.setMapFace(poly, channel, index, indices)


def _write_poly(node, faces, to_object, remap, *, reuse_host=False):
    ops = rt.polyop
    poly = node.baseObject
    vertices = {}
    face_ids = []
    materials, smoothing = defaultdict(list), defaultdict(list)
    mirrored = rt.dot(rt.cross(to_object.row1, to_object.row2), to_object.row3) < 0
    if mirrored:
        faces = [replace(face, corners=tuple(reversed(face.corners))) for face in faces]

    for face in faces:
        indices = []
        for corner in face.corners:
            if corner.key not in vertices:
                vertex = (corner.key[1] if reuse_host and corner.key[0] is False
                          else ops.createVert(poly, rt.Point3(*corner.point) * to_object))
                if not vertex:
                    raise RuntimeError("3ds Max could not create a cut vertex.")
                vertices[corner.key] = vertex
            indices.append(vertices[corner.key])
        index = ops.createPolygon(poly, rt.Array(*indices))
        if not index:
            raise RuntimeError("3ds Max could not create a valid welded polygon.")
        face_ids.append(index)
        material_id = remap.get(face.material, face.material) if face.source else face.material
        materials[material_id].append(index)
        smoothing[face.smoothing].append(index)

    for material_id, indices in materials.items():
        ops.setFaceMatID(poly, rt.Array(*indices), material_id)
    for mask, indices in smoothing.items():
        ops.setFaceSmoothGroup(poly, rt.Array(*indices), mask)
    _write_maps(poly, faces, face_ids, reuse_host)


def selected_polygons(target):
    if target is None or not rt.isValidNode(target):
        raise ValueError("Select a valid target mesh for the cut.")
    if rt.classOf(target.baseObject) != rt.Editable_Poly or len(target.modifiers):
        raise ValueError("Manual Cut needs an Editable Poly target with no modifiers above it.")
    if rt.polyop.getDeadFaces(target.baseObject).numberSet:
        raise ValueError("The target contains deleted polygon slots. Compact the Editable Poly before cutting.")
    selection = rt.polyop.getFaceSelection(target.baseObject)
    if not selection.numberSet:
        return ()
    bitarray_to_array = rt.execute("fn mabCutFaceIds faces = (faces as array)")
    return tuple(int(index) for index in bitarray_to_array(selection))


def _cut_geometry(target, insert, frame, face_ids, preview_lift=None):
    if target is None or not rt.isValidNode(target):
        raise ValueError("Pick a point on a valid target mesh first.")
    if insert is None or not rt.isValidNode(insert):
        raise ValueError("The preview must contain one insert mesh.")
    insert_frame = frame
    if preview_lift:
        insert_frame = rt.matrix3(frame.row1, frame.row2, frame.row3, frame.row4 + frame.row3 * preview_lift)
    return topology.join_selected(
        _read_poly(target, frame, False), _read_poly(insert, insert_frame, True),
        [index - 1 for index in face_ids],
    )


def _preview_mesh(faces, frame, name):
    node = rt.mesh(vertices=rt.Array(), faces=rt.Array(), name=name)
    try:
        rt.convertToPoly(node)
        _write_poly(node, faces, frame, {})
        rt.polyop.setFaceSelection(node, rt.execute("#{}"))
    except Exception:
        rt.delete(node)
        raise
    return node


def make_cut_outline(target, insert, frame, face_ids):
    outline = connector = insert_preview = None
    built = False
    try:
        with pymxs.redraw(False), pymxs.undo(False):
            cut = _cut_geometry(target, insert, frame, face_ids)
            outline = rt.splineShape(name="Open Kitbash Cut Preview")
            outline.wirecolor = rt.color(255, 201, 66)
            outline.renderable = False
            for index, seam in enumerate(cut.perimeters, 1):
                rt.addNewSpline(outline)
                for corner in seam:
                    point = rt.Point3(*corner.point) * frame
                    rt.addKnot(outline, index, rt.name("corner"), rt.name("line"), point)
                rt.close(outline, index)
            rt.updateShape(outline)
            outline.showFrozenInGray = False
            outline.isFrozen = True
            connector = _preview_mesh(cut.connector, frame, "Open Kitbash Connector Preview")
            # Offset the connector preview only, so coplanar grid faces don't obscure its edges.
            points = [corner.point for face in cut.connector for corner in face.corners]
            span = max(max(p[axis] for p in points) - min(p[axis] for p in points) for axis in (0, 1))
            connector.pos += frame.row3 * (span * 1e-4)
            connector.wirecolor = outline.wirecolor
            connector.renderable = False
            connector.showFrozenInGray = False
            connector.isFrozen = True
            if cut.normals_corrected:
                insert_preview = _preview_mesh(
                    [face for face in cut.faces if face.source], frame, "Open Kitbash Insert Preview"
                )
                insert_preview.material = insert.material
                insert_preview.wirecolor = insert.wirecolor
                insert_preview.renderable = False
                insert_preview.showFrozenInGray = False
                insert_preview.isFrozen = True
            built = True
        if not built:
            raise RuntimeError("3ds Max could not build the cut preview.")
        return (outline, connector, insert_preview, cut.lift, len(cut.connector),
                sum(len(face.corners) == 4 for face in cut.connector), cut.normals_corrected)
    except Exception:
        with pymxs.undo(False):
            for preview in (outline, connector, insert_preview):
                if preview is not None and rt.isValidNode(preview):
                    rt.delete(preview)
        raise


def commit_cut(target, insert, frame, face_ids, outline, preview_lift=None, *, result_target=None):
    """Validate on a temporary mesh before replacing the target's evaluated geometry."""
    staged = None
    built = False
    result_target = target if result_target is None else result_target
    try:
        with pymxs.redraw(False), pymxs.undo(False):
            cut = _cut_geometry(target, insert, frame, face_ids, preview_lift)
            faces, seams = cut.faces, cut.perimeters
            if (cut.lift is None) != (preview_lift is None) or abs((cut.lift or 0) - (preview_lift or 0)) > 0.0001:
                raise ValueError("The connector clearance changed. Build a new cut preview.")
            if outline is None or not rt.isValidNode(outline) or rt.numSplines(outline) != len(seams):
                raise ValueError("Build a new cut preview before committing.")
            if any(
                rt.numKnots(outline, spline) != len(seam) or any(
                    rt.distance(rt.getKnotPoint(outline, spline, index), rt.Point3(*corner.point) * frame) > 0.0001
                    for index, corner in enumerate(seam, 1)
                )
                for spline, seam in enumerate(seams, 1)
            ):
                raise ValueError("The cut changed. Build a new cut preview.")
            material, remap = _materials(result_target, insert, faces)
            staged = rt.copy(target)
            staged.name = "Open Kitbash Cut Result"
            staged.isHidden = True
            poly = staged.baseObject
            retained = rt.polyop.getNumFaces(poly) - len(face_ids)
            rt.polyop.deleteFaces(poly, rt.Array(*face_ids), delIsoVerts=False)
            if rt.polyop.getNumFaces(poly) != retained:
                raise RuntimeError("3ds Max could not remove the selected polygons.")
            # The clone retains the untouched faces, their vertex order, and their map indices.
            _write_poly(staged, faces[retained:], frame * rt.inverse(staged.objectTransform), remap, reuse_host=True)
            rt.polyop.deleteIsoVerts(poly)
            rt.polyop.setFaceSelection(poly, rt.execute("#{}"))
            built = rt.polyop.getNumFaces(poly) == len(faces)

        if not built:
            raise RuntimeError("3ds Max could not validate the new mesh.")
        error = None
        with pymxs.undo(True, "Open Kitbash: Cut and Weld"):
            try:
                rt.instanceReplace(result_target, staged)
                result_target.material = material
            except Exception as exc:
                error = exc
                raise
        if error is not None:
            raise error
    finally:
        if staged is not None and rt.isValidNode(staged):
            with pymxs.undo(False):
                rt.delete(staged)
