
"""Manage one editable placement in the current 3ds Max scene."""

import os

import pymxs

from . import boolean_cut, io_manager, mesh_ops
from .asset_profile import AXES, read_profile
from .surface import surface_frame
from .surface_cut import commit_cut, make_cut_outline, selected_polygons

rt = pymxs.runtime


def _valid_nodes(nodes):
    return [node for node in nodes if rt.isValidNode(node)]


def _node_handles(nodes):
    return {rt.getHandleByAnim(node) for node in nodes}


def _select(nodes):
    nodes = _valid_nodes(nodes)
    if nodes:
        rt.select(rt.Array(*nodes))
    else:
        rt.clearSelection()


def _delete_nodes(nodes):
    nodes = _valid_nodes(nodes)
    if nodes:
        with pymxs.undo(False):
            rt.delete(rt.Array(*nodes))


class Placement:
    def __init__(self, nodes, source_selection, file_path):
        self.nodes = nodes
        self.authored_cutters = tuple(node for node in nodes if boolean_cut.is_cutter(node))
        for cutter in self.authored_cutters:
            cutter.isHidden = True
            cutter.renderable = False
        self.generated_cutters = []
        self.boolean_modifier = None
        self.boolean_target = None
        self.boolean_baseline = None
        self.pick_proxy = None
        self.placed_contact_frame = None
        self.file_path = file_path
        self.source_selection = source_selection
        self.target = source_selection[0] if source_selection else None
        self.target_position = (
            self.target.pos if self.target is not None and rt.isValidNode(self.target)
            else rt.Point3(0, 0, 0)
        )
        handles = _node_handles(nodes)
        self.roots = [
            (node, node.transform) for node in nodes
            if node.parent is None or rt.getHandleByAnim(node.parent) not in handles
        ]

        self.source_pivot = self.roots[0][1].row4 if len(self.roots) == 1 else rt.Point3(0, 0, 0)
        self.surface_target = None
        self.surface_tm = None
        self.cut_outline = None
        self.cut_connector = None
        self.cut_insert_preview = None
        self.cut_insert_hidden = None
        self.cut_lift = None
        self.cut_insert_transform = None
        self.cut_connector_faces = 0
        self.cut_connector_quads = 0
        self.cut_normals_corrected = 0
        self.cut_face_ids = ()
        self.cut_target_copy = None
        self.cut_selection_open = False
        self.hidden_for_cut = []
        identity = rt.matrix3(1)
        boxes = [rt.nodeGetBoundingBox(node, identity) for node in self.visible_geometry()]
        self.bounds = None
        if boxes:
            self.bounds = (
                tuple(min(getattr(box[0], axis) for box in boxes) for axis in "xyz"),
                tuple(max(getattr(box[1], axis) for box in boxes) for axis in "xyz"),
            )
        self.configure_contact(read_profile(file_path))

    def configure_contact(self, profile):
        direction = AXES[profile.outward]
        point = self.source_pivot
        if profile.contact is not None:
            point = rt.Point3(*profile.contact)
        elif self.bounds:
            low, high = self.bounds
            point = rt.Point3(*(a if sign > 0 else b if sign < 0 else (a + b) / 2
                                for a, b, sign in zip(low, high, direction)))
        self.contact_frame = surface_frame(point, rt.Point3(*direction))
        self.default_surface_scale = profile.scale

    def set_surface(self, target, ray):
        self.surface_tm = surface_frame(ray.pos, ray.dir)
        self.surface_target = target

    def pick_target(self):
        preview = _node_handles(_valid_nodes(self.nodes))
        candidates = [*rt.selection, self.surface_target, self.target]
        return next((node for node in candidates
                     if node is not None and rt.isValidNode(node)
                     and rt.getHandleByAnim(node) not in preview
                     and rt.superClassOf(node) == rt.GeometryClass), None)

    def clear_cut_outline(self):
        _delete_nodes([node for node in (self.cut_outline, self.cut_connector, self.cut_insert_preview) if node is not None])
        self.cut_outline = self.cut_connector = self.cut_insert_preview = None
        if self.cut_insert_hidden is not None:
            node, was_hidden = self.cut_insert_hidden
            if rt.isValidNode(node):
                with pymxs.undo(False):
                    node.isHidden = was_hidden
            self.cut_insert_hidden = None
        if self.cut_insert_transform is not None:
            node, transform = self.cut_insert_transform
            if rt.isValidNode(node):
                with pymxs.undo(False):
                    node.transform = transform
            self.cut_insert_transform = None
        self.cut_lift = None
        self.cut_connector_faces = 0
        self.cut_connector_quads = 0
        self.cut_normals_corrected = 0
        self.cut_face_ids = ()

    def show_cut_insert(self):
        with pymxs.undo(False):
            for node in _valid_nodes(self.hidden_for_cut):
                node.isHidden = False
        self.hidden_for_cut.clear()

    def close_cut_selection(self):
        copy = self.cut_target_copy
        if not self.cut_selection_open and copy is None:
            return
        self.cut_selection_open = False
        self.cut_target_copy = None
        target = self.surface_target
        working = target if copy is None else copy
        with pymxs.undo(False):
            selected = working is not None and rt.isValidNode(working) and working in rt.selection
            if selected and rt.subObjectLevel == 4:
                rt.subObjectLevel = 0
            if copy is not None:
                _delete_nodes([copy])
                if target is not None and rt.isValidNode(target):
                    target.isHidden = False
                    if selected:
                        _select([target])

    def select_cut_faces(self):
        original, _, _ = self._cut_input()
        self.clear_cut_outline()
        try:
            with pymxs.undo(False), pymxs.redraw(False):
                target = self.cut_target_copy
                if target is None or not rt.isValidNode(target):
                    target = original
                    if rt.classOf(original.baseObject) != rt.Editable_Poly or len(original.modifiers):
                        target = self.cut_target_copy = rt.copy(original)
                        target.name = rt.uniqueName(original.name + " Cut Selection")
                        target.wirecolor = original.wirecolor
                        rt.convertToPoly(target)
                        original.isHidden = True
                selected_polygons(target)
                rt.setCommandPanelTaskMode(mode=rt.name("modify"))
                if rt.selection.count != 1 or rt.selection[0] != target:
                    rt.subObjectLevel = 0
                    _select([target])
                rt.modPanel.setCurrentObject(target.baseObject, node=target)
                rt.subObjectLevel = 4
                self.cut_selection_open = True
                for node in _valid_nodes(self.nodes):
                    if not node.isHidden:
                        node.isHidden = True
                        self.hidden_for_cut.append(node)
        except Exception:
            self.close_cut_selection()
            self.show_cut_insert()
            raise
        rt.redrawViews()

    def selected_cut_faces(self):
        original, _, _ = self._cut_input()
        target = self.cut_target_copy if self.cut_target_copy is not None else original
        if not self.cut_selection_open and not self._editing_cut_faces(target):
            raise ValueError("Click Select Cut Faces, then select target polygons in the viewport.")
        ids = selected_polygons(target)
        if not ids:
            raise ValueError("No target polygons selected. Select the faces to remove in the viewport.")
        return ids

    def _editing_cut_faces(self, target):
        return rt.selection.count == 1 and rt.selection[0] == target and rt.subObjectLevel == 4

    def _cut_input(self):
        if self.surface_tm is None:
            raise ValueError("Pick a surface point before cutting.")
        geometry = self.visible_geometry()
        if len(geometry) != 1:
            raise ValueError("Cut and Weld needs one insert mesh with a contact border.")
        return self.surface_target, geometry[0], self.surface_tm

    def preview_cut(self, face_ids):
        self.clear_cut_outline()
        original, insert, frame = self._cut_input()
        target = self.cut_target_copy if self.cut_target_copy is not None else original
        try:
            (self.cut_outline, self.cut_connector, self.cut_insert_preview, self.cut_lift,
             self.cut_connector_faces, self.cut_connector_quads,
             self.cut_normals_corrected) = make_cut_outline(target, insert, frame, face_ids)
            if self.cut_lift:
                self.cut_insert_transform = insert, insert.transform
                with pymxs.undo(False):
                    insert.pos += frame.row3 * self.cut_lift
        except Exception:
            self.clear_cut_outline()
            raise
        self.cut_face_ids = face_ids
        self.show_cut_insert()
        if self.cut_insert_preview is not None:
            with pymxs.undo(False):
                self.cut_insert_hidden = insert, insert.isHidden
                insert.isHidden = True
        rt.redrawViews()

    def commit_surface_cut(self, face_ids):
        original, insert, frame = self._cut_input()
        target = self.cut_target_copy if self.cut_target_copy is not None else original
        current = selected_polygons(target)
        if face_ids != self.cut_face_ids or (
            current != face_ids and (current or self._editing_cut_faces(target))
        ):
            self.clear_cut_outline()
            raise ValueError("The selected polygons changed. Click Preview Cut again.")
        if target != original:
            with pymxs.undo(False):
                original.isHidden = False
        try:
            commit_cut(target, insert, frame, face_ids, self.cut_outline, self.cut_lift, result_target=original)
        except Exception:
            if target != original and rt.isValidNode(original):
                with pymxs.undo(False):
                    original.isHidden = True
            raise
        self.clear_cut_outline()
        self.close_cut_selection()
        _delete_nodes(self.nodes)
        with pymxs.undo(False):
            rt.subObjectLevel = 0
            _select([original])
        rt.redrawViews()
        return [original]

    def clear_boolean_preview(self, keep_cutters=False):
        with pymxs.undo(False):
            if self.boolean_target is not None and rt.isValidNode(self.boolean_target):
                if self.boolean_modifier is not None and self.boolean_modifier in self.boolean_target.modifiers:
                    rt.deleteModifier(self.boolean_target, self.boolean_modifier)
            if not keep_cutters:
                _delete_nodes(self.generated_cutters)
                self.generated_cutters.clear()
        self.boolean_modifier = self.boolean_target = self.boolean_baseline = None

    def preview_boolean(self):
        target = self.surface_target
        if target is None or self.surface_tm is None:
            raise ValueError("Pick the position of the insert on a target surface first.")
        if self.boolean_target == target and self.boolean_modifier in target.modifiers:
            return len(self.authored_cutters or self.generated_cutters)
        self.clear_boolean_preview(keep_cutters=True)
        with pymxs.redraw(False), pymxs.undo(False):
            cutters = self.authored_cutters or self.generated_cutters
            if not cutters:
                parent = self.primary_node()
                if parent is None:
                    raise ValueError("The insert has no renderable mesh to derive a Cutter from.")
                for volume in boolean_cut.mounting_volumes(self.visible_geometry(), self.placed_contact_frame):
                    self.generated_cutters.append(boolean_cut.build_cutter(
                        volume, self.placed_contact_frame, parent, rt.uniqueName("OKB_Cutter")
                    ))
                cutters = self.generated_cutters
            baseline = boolean_cut.surface_snapshot(target)
            modifier = boolean_cut.apply_difference(
                target, cutters, boolean_cut.cut_option(baseline), "Open Kitbash Boolean Preview"
            )
            self.boolean_target, self.boolean_modifier, self.boolean_baseline = target, modifier, baseline
        return len(cutters)

    def commit_boolean(self):
        self.preview_boolean()
        target = self.boolean_target
        cutters = tuple(self.authored_cutters or self.generated_cutters)
        boolean_cut.confirm_cut(target, self.boolean_baseline)
        self.clear_boolean_preview(keep_cutters=True)
        primary = self.primary_node()

        def connect(copies):
            owner = copies[rt.getHandleByAnim(primary)]
            operands = [copies[rt.getHandleByAnim(cutter)] for cutter in cutters]
            placed = list(copies.values())
            while owner.parent in placed:
                owner = owner.parent
            if owner in operands:
                raise ValueError("A Cutter cannot be the parent of the visible insert. Parent it to the insert instead.")
            for node in placed:
                if node != owner and node.parent not in placed:
                    node.parent = owner
            for operand in operands:
                operand.isHidden = True
                operand.renderable = False
            before = boolean_cut.surface_snapshot(target)
            boolean_cut.apply_difference(target, operands, boolean_cut.cut_option(before), "Open Kitbash Boolean Cut")
            boolean_cut.confirm_cut(target, before)
            return [owner]

        try:
            committed = self._clone_preview(
                "copy", False, "Open Kitbash: Boolean Cut",
                extra_nodes=self.generated_cutters, on_clone=connect,
            )
        except Exception:
            self.preview_boolean()
            raise
        self.clear_boolean_preview()
        _delete_nodes(self.nodes)
        with pymxs.undo(False):
            _select(committed)
        rt.redrawViews()
        return len(cutters)

    def apply_transform(self, position, rotation, scale):
        self.clear_cut_outline()
        if self.surface_tm is None:
            origin = rt.transMatrix(-self.source_pivot)
            destination = rt.transMatrix(self.target_position + rt.Point3(*position))
        else:
            origin = rt.inverse(self.contact_frame)
            scale = [value * self.default_surface_scale for value in scale]
            destination = rt.transMatrix(rt.Point3(*position)) * self.surface_tm
        rotation_tm = rt.rotateXMatrix(rotation[0]) * rt.rotateYMatrix(rotation[1]) * rt.rotateZMatrix(rotation[2])
        scale_tm = rt.scaleMatrix(rt.Point3(*scale))
        delta = origin * scale_tm * rotation_tm * destination
        self.placed_contact_frame = self.contact_frame * delta
        with pymxs.undo(False):
            for node, original in self.roots:
                if rt.isValidNode(node):
                    node.transform = original * delta
        rt.redrawViews()

    def primary_node(self):
        return next(iter(self.visible_geometry()), None)

    def visible_geometry(self):
        return [node for node in _valid_nodes(self.nodes)
                if node not in self.authored_cutters and rt.superClassOf(node) == rt.GeometryClass]

    def cancel(self):
        if self.pick_proxy is not None:
            _delete_nodes([self.pick_proxy])
            self.pick_proxy = None
        self.clear_boolean_preview()
        self.clear_cut_outline()
        self.close_cut_selection()
        _delete_nodes(self.nodes)
        with pymxs.undo(False):
            _select(self.source_selection)
        rt.redrawViews()

    def stamp(self, instance=False, collapse=False):
        return self._clone_preview(
            "instance" if instance else "copy",
            collapse and not instance,
            "Open Kitbash: Stamp Asset",
            keep_names=False,
        )

    def commit(self, collapse=False):
        committed = self._clone_preview("copy", collapse, "Open Kitbash: Place Asset")
        self.clear_cut_outline()
        _delete_nodes(self.nodes)
        with pymxs.undo(False):
            _select(committed)
        rt.redrawViews()
        return committed

    def _clone_preview(self, clone_type, collapse, undo_label, keep_names=True, extra_nodes=(), on_clone=None):
        nodes = _valid_nodes([*self.nodes, *extra_nodes])
        if not nodes:
            raise RuntimeError("The preview no longer exists in the scene.")

        # Only the final nodes belong to the undo entry. The editable preview stays
        # outside the undo stack so Undo cannot resurrect it.
        committed = []
        error = None
        with pymxs.undo(True, undo_label):
            try:
                success, sources, copies = rt.maxOps.cloneNodes(
                    rt.Array(*nodes),
                    cloneType=rt.name(clone_type),
                    expandHierarchy=False,
                    actualNodeList=pymxs.byref(None),
                    newNodes=pymxs.byref(None),
                )
                if not success or len(copies) != len(nodes):
                    raise RuntimeError("3ds Max could not copy the complete preview.")
                for source, copy in zip(sources, copies, strict=True):
                    if keep_names:
                        copy.name = source.name
                    if collapse and rt.superClassOf(copy) == rt.GeometryClass:
                        mesh_ops.finalize_and_collapse(copy)
                if on_clone is None:
                    committed = [copy for source, copy in zip(sources, copies, strict=True)
                                 if source not in self.authored_cutters]
                else:
                    committed = on_clone({rt.getHandleByAnim(source): copy
                                          for source, copy in zip(sources, copies, strict=True)})
            except Exception as exc:
                error = exc
                raise

        if error is not None:
            raise error
        return committed


def _import_fbx(file_path):
    rt.pluginManager.loadClass(rt.FbxImporter)
    rt.FbxImporterSetParam("PushSettings")
    try:
        rt.FbxImporterSetParam("Mode", rt.name("create"))
        if str(rt.FbxImporterGetParam("Mode")).lstrip("#").casefold() != "create":
            raise RuntimeError("3ds Max could not set the FBX importer to create new nodes.")
        return rt.importFile(file_path, rt.name("noPrompt"), using=rt.FbxImporter)
    finally:
        rt.FbxImporterSetParam("PopSettings")


def start_placement(file_path, previous=None):
    extension = os.path.splitext(file_path)[1].lower()
    if extension not in io_manager.ASSET_EXTENSIONS:
        raise ValueError(f"Unsupported format: {extension}")
    if not os.path.isfile(file_path):
        raise FileNotFoundError(file_path)

    selection = _valid_nodes(list(rt.selection))
    if previous:
        preview_handles = _node_handles(_valid_nodes(previous.nodes))
        if previous.cut_target_copy is not None:
            selection = [previous.surface_target if node == previous.cut_target_copy else node for node in selection]
            selection = _valid_nodes(selection)
        selection = [node for node in selection if rt.getHandleByAnim(node) not in preview_handles]
        if not selection:
            selection = _valid_nodes(previous.source_selection)

    before = _node_handles(rt.objects)
    file_path = os.path.normpath(file_path).replace("\\", "/")
    try:
        with pymxs.undo(False):
            if extension == ".max":
                success = rt.mergeMAXFile(file_path, rt.name("autoRenameDups"), noPrompt=True)
            elif extension == ".fbx":
                success = _import_fbx(file_path)
            else:
                success = rt.importFile(file_path, rt.name("noPrompt"))
            nodes = [node for node in rt.objects if rt.getHandleByAnim(node) not in before]
            if not success or not nodes:
                raise RuntimeError("3ds Max did not import any nodes.")
            placement = Placement(nodes, selection, file_path)
            _select(nodes)
    except Exception:
        _delete_nodes([node for node in rt.objects if rt.getHandleByAnim(node) not in before])
        with pymxs.undo(False):
            _select(_valid_nodes(previous.nodes) if previous else selection)
        raise

    if previous:
        previous.clear_boolean_preview()
        previous.clear_cut_outline()
        previous.close_cut_selection()
        _delete_nodes(previous.nodes)
    return placement
