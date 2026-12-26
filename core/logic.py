
import logging
import weakref
import os
import shutil
from logging.handlers import RotatingFileHandler

import pymxs
from PySide6 import QtWidgets, QtCore

from . import config_manager, constants, io_manager, mesh_ops
from .asset_profile import AssetProfile, normalize_tags, profile_path, read_profile, save_profile
from .placement import start_placement
from .surface import stop_surface_tracking, track_surface
from ..ui import add_asset_dialog, asset_placement, settings_dialog

rt = pymxs.runtime
_save_window = None


def discard_preview_before_save():
    window = _save_window() if _save_window is not None else None
    if window is not None and window.placement is not None:
        stop_surface_tracking()
        cancel_kitbash(window)
        if window.placement is None:
            window.log_message("Uncommitted placement cancelled before saving the scene.")


def initialize_app(window):
    global _save_window
    _save_window = weakref.ref(window)
    callback_id = rt.name("MABOpenKitbashSavePreview")
    rt.callbacks.removeScripts(id=callback_id)
    rt.callbacks.addScript(
        rt.name("filePreSave"),
        'python.Execute "import _mab_openkitbash.core.logic as okb; okb.discard_preview_before_save()"',
        id=callback_id, persistent=False,
    )
    for button, handler in (
        (window.btn_refresh, refresh_library),
        (window.btn_settings, open_settings),
        (window.btn_add_to_lib, add_selection_to_library),
        (window.btn_pick_surface, pick_surface),
        (window.btn_select_cut_faces, select_cut_faces),
        (window.btn_preview_cut, preview_surface_cut),
        (window.btn_stamp, stamp_surface),
        (window.btn_commit, commit_kitbash),
        (window.btn_cancel, cancel_kitbash),
        (window.btn_mirror, mirror_asset),
        (window.btn_reset_tm, reset_all_transforms),
    ):
        button.clicked.connect(lambda checked=False, action=handler: action(window))

    for button, name, handler in (
        (window.btn_add_conform, "Conform", mesh_ops.add_conform_modifier),
        (window.btn_add_boolean, "Boolean", mesh_ops.add_boolean_modifier),
        (window.btn_add_Array, "Array", mesh_ops.add_array_modifier),
        (window.btn_add_Symmetry, "Symmetry", mesh_ops.add_symmetry_modifier),
        (window.btn_add_chamfer, "Chamfer", mesh_ops.add_chamfer_modifier),
        (window.btn_add_Bend, "Bend", mesh_ops.add_bend_modifier),
        (window.btn_add_FFD, "FFD", mesh_ops.add_ffd_modifier),
        (window.btn_add_xform, "XForm", mesh_ops.add_xform_modifier),
    ):
        button.clicked.connect(
            lambda checked=False, label=name, action=handler: apply_modifier(window, label, action)
        )

    for axis, (combo, spin, values) in window.transform_controls.items():
        combo.currentIndexChanged.connect(
            lambda index, name=axis: sync_axis(window, name, index)
        )
        spin.valueChanged.connect(
            lambda value, name=axis: change_axis_value(window, name, value)
        )
    window.spin_scale_uniform.valueChanged.connect(lambda: apply_transforms_to_max(window))
    window.search_bar.textChanged.connect(window.filter_models)
    window.check_cut.toggled.connect(lambda enabled: set_cut_mode(window, enabled))
    window.check_cut_mode.currentIndexChanged.connect(lambda: set_cut_mode(window, window.check_cut.isChecked()))
    window.library_tree.currentItemChanged.connect(lambda item, previous: show_collection(window, item))

    refresh_library(window)


def refresh_library(window):
    config = config_manager.load_config()
    window.library_root = config.get("library_path")
    window.library_data = io_manager.get_library_structure(window.library_root)
    window.all_models = [model for models in window.library_data.values() for model in models]
    window.models_by_path = {io_manager.path_key(model["max"]): model for model in window.all_models}
    favorites = {io_manager.path_key(path) for path in config["favorites"]}
    window.favorite_models = [model for path, model in window.models_by_path.items() if path in favorites]
    window.recent_models = _recent_models(window, config)
    tags = normalize_tags(tag for model in window.all_models for tag in model["tags"])
    window.set_search_tags(sorted(tags, key=str.casefold))
    old_item = window.library_tree.currentItem()
    old_key = old_item.data(0, QtCore.Qt.UserRole) if old_item else None
    with QtCore.QSignalBlocker(window.library_tree):
        window.folder_root.takeChildren()
        items = {
            ".": window.folder_root,
            ("collection", "favorites"): window.fav_root,
            ("collection", "recent"): window.recent_root,
        }
        for relative in window.library_data:
            if relative == ".":
                continue
            parent = os.path.dirname(relative) or "."
            item = QtWidgets.QTreeWidgetItem(items[parent], [os.path.basename(relative)])
            item.setIcon(0, window.style().standardIcon(QtWidgets.QStyle.SP_DirIcon))
            item.setData(0, QtCore.Qt.UserRole, relative)
            items[relative] = item
        current = items.get(old_key, window.folder_root) if old_item else window.folder_root
        window.library_tree.setCurrentItem(current)
        window.folder_root.setExpanded(True)

    show_collection(window, current)
    if not window.library_data:
        window.log_message("Choose an existing library folder in Settings.", "warn")


def show_collection(window, item):
    if item is window.fav_root:
        models = window.favorite_models
    elif item is window.recent_root:
        models = window.recent_models
    elif item is window.folder_root:
        models = window.all_models
    elif item is not None:
        models = window.library_data.get(item.data(0, QtCore.Qt.UserRole), [])
    else:
        models = []
    window.display_models(models)


def _recent_models(window, config):
    return [window.models_by_path[key] for path in config["recent"]
            if (key := io_manager.path_key(path)) in window.models_by_path]


def _record_recent(window, path):
    config = config_manager.load_config()
    key = io_manager.path_key(path)
    remaining = [item for item in config["recent"] if io_manager.path_key(item) != key]
    config["recent"] = [path, *remaining[:39]]
    try:
        config_manager.save_config(config)
    except OSError as exc:
        window.log_message(f"Placement saved. Recent list could not be updated: {exc}", "warn")
        return
    window.recent_models = _recent_models(window, config)
    if window.library_tree.currentItem() is window.recent_root:
        show_collection(window, window.recent_root)


def _library_location(relative="."):
    return io_manager.library_path(config_manager.load_config().get("library_path"), relative)


def _update_library_references(old_path, new_path=None, directory=False):
    config = config_manager.load_config()
    old_key = io_manager.path_key(old_path)
    changed = False
    for name in ("favorites", "recent"):
        previous = config[name]
        updated = []
        for path in previous:
            key = io_manager.path_key(path)
            if key != old_key and not (directory and key.startswith(old_key + os.sep)):
                updated.append(path)
            elif new_path is not None:
                updated.append(os.path.join(new_path, os.path.relpath(os.path.realpath(path), old_path))
                               if directory else new_path)
        config[name] = updated
        changed |= updated != previous
    if changed:
        config_manager.save_config(config)


def create_new_category(window, parent="."):
    name, accepted = QtWidgets.QInputDialog.getText(window, "New Category", "Folder Name:")
    if accepted:
        try:
            path = _library_location(os.path.join(parent, io_manager.valid_name(name)))
            os.mkdir(path)
        except (OSError, ValueError) as exc:
            window.log_message(f"Create folder failed: {exc}", "error")
        else:
            refresh_library(window)


def rename_category(window, relative):
    parent, old_name = os.path.split(relative)
    name, accepted = QtWidgets.QInputDialog.getText(window, "Rename Folder", "New Name:", text=old_name)
    if accepted:
        try:
            source = _library_location(relative)
            destination = _library_location(os.path.join(parent, io_manager.valid_name(name)))
            os.rename(source, destination)
            _update_library_references(source, destination, directory=True)
        except (OSError, ValueError) as exc:
            window.log_message(f"Rename folder failed: {exc}", "error")
        finally:
            refresh_library(window)


def delete_category(window, relative):
    if relative in ("", "."):
        return
    result = QtWidgets.QMessageBox.question(window, "Delete Folder", f"Permanently delete '{relative}' and its contents?")
    if result == QtWidgets.QMessageBox.Yes:
        try:
            path = _library_location(relative)
            if io_manager.path_key(path) == io_manager.path_key(_library_location()):
                raise ValueError("Choose a subfolder to delete.")
            shutil.rmtree(path)
            _update_library_references(path, directory=True)
        except (OSError, ValueError) as exc:
            window.log_message(f"Delete folder failed: {exc}", "error")
        finally:
            refresh_library(window)


def update_single_asset_thumbnail(file_path, window):
    try:
        file_path = _library_location(file_path)
        if not os.path.isfile(file_path):
            raise FileNotFoundError(file_path)
        if not io_manager.generate_thumbnail(io_manager.thumbnail_path(file_path, for_write=True)):
            raise RuntimeError("3ds Max could not capture the active viewport.")
    except (OSError, ValueError, RuntimeError) as exc:
        window.log_message(f"Thumbnail update failed: {exc}", "error")
    else:
        refresh_library(window)
        window.log_message(f"Thumbnail updated: {os.path.basename(file_path)}")


def rename_asset(file_path, window):
    old_name, extension = os.path.splitext(os.path.basename(file_path))
    name, accepted = QtWidgets.QInputDialog.getText(window, "Rename Asset", "New Name:", text=old_name)
    if not accepted or name.strip() == old_name:
        return
    try:
        file_path = _library_location(file_path)
        new_path = _library_location(os.path.join(os.path.dirname(file_path),
                                                io_manager.valid_name(name) + extension))
        old_image = io_manager.thumbnail_path(file_path, for_write=True)
        new_image = io_manager.thumbnail_path(new_path, for_write=True)
        moved = []
        try:
            for source, destination in (
                (file_path, new_path),
                (old_image, new_image),
                (profile_path(file_path), profile_path(new_path)),
            ):
                if source != destination and os.path.isfile(source):
                    os.rename(source, destination)
                    moved.append((source, destination))
        except OSError:
            for source, destination in reversed(moved):
                os.rename(destination, source)
            raise
        _update_library_references(file_path, new_path)
    except (OSError, ValueError) as exc:
        window.log_message(f"Rename asset failed: {exc}", "error")
    else:
        placement = window.placement
        if placement is not None and io_manager.path_key(placement.file_path) == io_manager.path_key(file_path):
            placement.file_path = new_path
        window.selected_asset_path = new_path
        window.log_message(f"Renamed to: {os.path.basename(new_path)}")
    finally:
        refresh_library(window)


def delete_asset(file_path, window):
    name = os.path.basename(file_path)
    result = QtWidgets.QMessageBox.question(window, "Delete Asset", f"Permanently delete '{name}'?")
    if result != QtWidgets.QMessageBox.Yes:
        return
    try:
        file_path = _library_location(file_path)
        image = io_manager.thumbnail_path(file_path, for_write=True)
        os.remove(file_path)
        for companion in (image, profile_path(file_path)):
            if os.path.isfile(companion):
                os.remove(companion)
        _update_library_references(file_path)
    except (OSError, ValueError) as exc:
        window.log_message(f"Delete asset failed: {exc}", "error")
    finally:
        refresh_library(window)


def is_favorite(file_path):
    key = io_manager.path_key(file_path)
    return any(io_manager.path_key(path) == key for path in config_manager.load_config()["favorites"])


def toggle_favorite(file_path, window):
    config = config_manager.load_config()
    key = io_manager.path_key(file_path)
    favorites = config["favorites"]
    updated = [path for path in favorites if io_manager.path_key(path) != key]
    if updated == favorites:
        updated.append(file_path)
    config["favorites"] = updated
    try:
        config_manager.save_config(config)
    except OSError as exc:
        window.log_message(f"Could not update favorites: {exc}", "error")
    else:
        refresh_library(window)


def edit_asset_placement(file_path, window):
    try:
        file_path = _library_location(file_path)
        if not os.path.isfile(file_path):
            raise FileNotFoundError(file_path)
        active = window.placement
        if active is not None and io_manager.path_key(active.file_path) != io_manager.path_key(file_path):
            active = None
        hint = tuple(getattr(active.source_pivot, axis) for axis in "xyz") if active is not None else None
        dialog = asset_placement.EditAssetPlacementDialog(
            os.path.basename(file_path), read_profile(file_path), hint, window
        )
        if dialog.exec() != QtWidgets.QDialog.Accepted:
            return
        profile = dialog.fields.profile()
        save_profile(file_path, profile)
        if active is not None:
            active.clear_boolean_preview()
            active.configure_contact(profile)
            apply_transforms_to_max(window)
        refresh_library(window)
        window.log_message(f"Asset details saved for {os.path.basename(file_path)}.")
    except (OSError, ValueError, RuntimeError) as exc:
        window.log_message(f"Could not save placement settings: {exc}", "error")


def add_selection_to_library(window):
    if not rt.selection.count:
        window.log_message("Select an object in 3ds Max first.", "warn")
        return
    try:
        root = _library_location()
        folders = list(io_manager.get_library_structure(root))
        pivot = rt.selection[0].pos
        dialog = add_asset_dialog.AddAssetDialog(folders, window, (pivot.x, pivot.y, pivot.z))
        if dialog.exec() != QtWidgets.QDialog.Accepted:
            return
        folder, name = dialog.get_values()
        name = io_manager.valid_name(name)
        file_path = _library_location(os.path.join(folder, name + ".max"))
        has_thumbnail = io_manager.save_asset(rt.selection, file_path)
        profile = dialog.placement_fields.profile()
    except (OSError, ValueError, RuntimeError) as exc:
        window.log_message(f"Save asset failed: {exc}", "error")
        return
    if profile != AssetProfile():
        try:
            save_profile(file_path, profile)
        except OSError as exc:
            refresh_library(window)
            window.log_message(f"Asset saved. Placement settings could not be written: {exc}", "warn")
            return
    refresh_library(window)
    if has_thumbnail:
        window.log_message(f"Asset '{name}' saved to the library.")
    else:
        window.log_message(f"Asset '{name}' saved. Thumbnail capture failed.", "warn")


def open_settings(window):
    config = config_manager.load_config()
    dialog = settings_dialog.SettingsDialog(window, config.get("library_path") or "")
    if dialog.exec() != QtWidgets.QDialog.Accepted:
        return
    try:
        config["library_path"] = io_manager.library_path(dialog.get_path().strip())
        config_manager.save_config(config)
    except (OSError, ValueError) as exc:
        window.log_message(f"Settings could not be saved: {exc}", "error")
    else:
        refresh_library(window)


def sync_axis(window, name, index):
    _, spin, values = window.transform_controls[name]
    with QtCore.QSignalBlocker(spin):
        spin.setValue(values[index])


def change_axis_value(window, name, value):
    combo, _, values = window.transform_controls[name]
    values[combo.currentIndex()] = value
    apply_transforms_to_max(window)


def apply_transforms_to_max(window, raise_on_error=False):
    if window.placement is None:
        return
    position = window.transform_controls["position"][2]
    rotation = window.transform_controls["rotation"][2]
    uniform = window.spin_scale_uniform.value()
    scale = [uniform * axis * sign
             for axis, sign in zip(window.transform_controls["scale"][2], window.mirror_signs)]
    preview_was_ready = window.placement.cut_outline is not None
    try:
        window.placement.apply_transform(position, rotation, scale)
    except RuntimeError as exc:
        if raise_on_error:
            raise
        window.log_message(f"Could not transform the preview: {exc}", "error")
    if preview_was_ready:
        window.set_placement_active(True)


def reset_all_transforms(window):
    defaults = {"position": (2, 0.0), "rotation": (2, 0.0), "scale": (0, 1.0)}
    for name, (combo, spin, values) in window.transform_controls.items():
        index, value = defaults[name]
        values[:] = [value] * 3
        with QtCore.QSignalBlocker(combo), QtCore.QSignalBlocker(spin):
            combo.setCurrentIndex(index)
            spin.setValue(value)
    with QtCore.QSignalBlocker(window.spin_scale_uniform):
        window.spin_scale_uniform.setValue(1.0)
    window.mirror_signs[:] = [1, 1, 1]
    apply_transforms_to_max(window)


def mirror_asset(window):
    if window.placement is not None:
        axis = window.combo_scale_axis.currentIndex()
        window.mirror_signs[axis] *= -1
        apply_transforms_to_max(window)


def execute_kitbash_process(file_path, window):
    try:
        window.placement = start_placement(file_path, window.placement)
    except (OSError, ValueError, RuntimeError) as exc:
        window.log_message(f"Import failed: {exc}", "error")
        return
    window.selected_asset_path = file_path
    window.update_card_selection()
    window.set_placement_active(True)
    if window.placement.authored_cutters and not window.check_cut.isChecked():
        window.check_cut_mode.setCurrentIndex(0)
        window.check_cut.setChecked(True)
    window.log_message(f"Preview: {os.path.basename(file_path)}")
    apply_transforms_to_max(window)


def pick_surface(window):
    placement = window.placement
    if placement is None:
        return
    placement.clear_cut_outline()
    placement.close_cut_selection()
    placement.show_cut_insert()
    prior_target, prior_frame = placement.surface_target, placement.surface_tm
    boolean_mode = _boolean_cut_mode(window)
    prior_preview = placement.boolean_modifier is not None
    excluded = {rt.getHandleByAnim(node) for node in placement.nodes if rt.isValidNode(node)}
    proxy = proxy_target = None
    accepted = False

    def resolve(ray):
        nearest = None
        nearest_distance = float("inf")
        for node, hit in rt.intersectRayScene(ray):
            if node == proxy:
                node = proxy_target
            elif node == proxy_target:
                continue
            if (not rt.isValidNode(node) or node.isHidden or node.isFrozen
                    or rt.getHandleByAnim(node) in excluded):
                continue
            distance = rt.distance(ray.pos, hit.pos)
            if distance < nearest_distance:
                nearest = node, hit
                nearest_distance = distance
        return nearest

    def update(message, result):
        nonlocal accepted
        nonlocal proxy, proxy_target
        if message == "mouseabort":
            return False
        if result is not None:
            target, hit = result
            if boolean_mode and target != proxy_target:
                placement.clear_boolean_preview(keep_cutters=True)
                # Pick against the uncut surface while the live Boolean moves.
                with pymxs.undo(False), pymxs.redraw(False):
                    if proxy is not None and rt.isValidNode(proxy):
                        rt.delete(proxy)
                    proxy = placement.pick_proxy = rt.copy(target)
                    proxy.isHidden = True
                    proxy.renderable = False
                    rt.convertToMesh(proxy)
                proxy_target = target
            placement.set_surface(target, hit)
            apply_transforms_to_max(window, raise_on_error=True)
            if boolean_mode:
                placement.preview_boolean()
            if message == "mousepoint":
                accepted = True
                return False
        elif message == "mousepoint":
            window.log_message("No target at that point. Click a visible mesh in the viewport.", "warn")
        return True

    window.log_message("Click the target surface. Right-click or Escape to cancel the pick.")
    window.set_workflow_busy("Pick a surface in the viewport · Esc to cancel")
    try:
        if boolean_mode:
            placement.clear_boolean_preview(keep_cutters=True)
        track_surface(None, update, "Place insert on the surface", resolve_ray=resolve)
    except Exception as exc:
        if boolean_mode:
            _log_cut(window, "Place Boolean Cutter", f"{type(exc).__name__}: {exc}", error=exc)
        else:
            window.log_message(f"Surface pick failed: {exc}", "error")
    else:
        if accepted:
            window.log_message(f"Surface point picked on {placement.surface_target.name}.")
            if boolean_mode:
                commit_kitbash(window)
        else:
            window.log_message("Surface pick cancelled.")
    finally:
        if proxy is not None and rt.isValidNode(proxy):
            with pymxs.undo(False):
                rt.delete(proxy)
        placement.pick_proxy = None
        if not accepted and window.placement is placement:
            if boolean_mode:
                placement.clear_boolean_preview(keep_cutters=prior_preview)
            placement.surface_target, placement.surface_tm = prior_target, prior_frame
            apply_transforms_to_max(window)
            if boolean_mode and prior_preview:
                preview_surface_cut(window)
        window.set_workflow_busy(None)
    return accepted and window.placement is placement


def stamp_surface(window):
    placement = window.placement
    if placement is None or window.check_cut.isChecked():
        return
    target = placement.pick_target()
    if target is None:
        window.log_message("Select a target mesh before starting Stamp.", "warn")
        return

    instance = window.combo_stamp.currentData()
    collapse = window.check_collapse.isChecked()
    count = 0

    accepted = False

    def update(message, hit):
        nonlocal accepted
        if message == "mouseabort":
            return False
        if hit is not None and message in ("freemove", "mousemove", "mousepoint"):
            placement.set_surface(target, hit)
            apply_transforms_to_max(window, raise_on_error=True)
            if message == "mousepoint":
                accepted = True
                return False
        return True

    window.log_message("Click the target to stamp. Right-click or Escape to finish.")
    window.set_workflow_busy("Stamp in the viewport · Esc to finish")
    error = None
    try:
        while window.placement is placement:
            accepted = False
            track_surface(target, update, "Stamp assets on the surface")
            if not accepted:
                break
            # Leave Max's native mouse command before recording this click.
            placement.stamp(instance=instance, collapse=collapse)
            count += 1
            rt.redrawViews()
            window.log_message(f"Stamped {count}. Right-click or Escape to finish.")
    except (RuntimeError, ValueError) as exc:
        error = exc
    finally:
        if window.placement is placement:
            cancel_kitbash(window)
        window.set_workflow_busy(None)
    if error is not None:
        window.log_message(f"Stamp stopped after {count} placement(s): {error}", "error")
    else:
        window.log_message(f"Stamped {count} asset(s).")
    if count:
        _record_recent(window, placement.file_path)


def _boolean_cut_mode(window):
    return window.check_cut.isChecked() and window.check_cut_mode.currentData() == "boolean"


def set_cut_mode(window, enabled):
    boolean_mode = _boolean_cut_mode(window)
    window.check_cut_mode.setVisible(enabled)
    window.btn_select_cut_faces.setVisible(enabled and not boolean_mode)
    window.btn_preview_cut.setVisible(enabled and not boolean_mode)
    window.btn_pick_surface.setText("Place && Cut" if boolean_mode else "Pick Surface Point")
    window.check_collapse.setEnabled(not enabled)
    placement = window.placement
    if placement is not None:
        if not boolean_mode:
            placement.clear_boolean_preview()
        if boolean_mode or not enabled:
            placement.clear_cut_outline()
            placement.close_cut_selection()
            placement.show_cut_insert()
        rt.redrawViews()
    window.set_placement_active(placement is not None)


def _log_cut(window, stage, message, face_ids=None, error=None):
    placement = window.placement
    target = placement.surface_target
    target_name = target.name if target is not None and rt.isValidNode(target) else "(none)"
    details = f"{stage} | Target: {target_name} | Asset: {os.path.basename(placement.file_path)}"
    if face_ids is not None:
        details += f" | Polygons ({len(face_ids)}): {', '.join(map(str, face_ids)) or '(none)'}"
    entry = f"{details}\n{message}"
    window.log_message(entry, "error" if error else "info")
    path = constants.CUT_LOG_PATH
    try:
        logger = logging.getLogger("_mab_openkitbash.cut")
        if not logger.handlers:
            path.parent.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=2, encoding="utf-8", delay=True)
            handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
            logger.addHandler(handler)
            logger.setLevel(logging.INFO)
            logger.propagate = False
        logger.log(logging.ERROR if error else logging.INFO, entry, exc_info=error)
    except OSError as exc:
        window.log_message(f"Could not save log to {path}: {exc}", "warn")


def select_cut_faces(window):
    placement = window.placement
    if placement is None:
        return
    if placement.surface_tm is None and not pick_surface(window):
        return
    try:
        placement.select_cut_faces()
    except Exception as exc:
        _log_cut(window, "Select Cut Faces", f"{type(exc).__name__}: {exc}", error=exc)
    else:
        message = "Select the target polygons you want to remove, then click Preview Cut."
        if placement.cut_target_copy is not None:
            message += " Commit will bake the evaluated target to Editable Poly. Undo restores the original."
        window.log_message(message)
    window.set_placement_active(window.placement is not None)


def preview_surface_cut(window):
    if window.placement is None:
        return
    if _boolean_cut_mode(window):
        try:
            count = window.placement.preview_boolean()
        except Exception as exc:
            _log_cut(window, "Preview Boolean Cut", f"{type(exc).__name__}: {exc}", error=exc)
        else:
            _log_cut(window, "Preview Boolean Cut", f"Live subtraction with {count} Cutter operand(s). Review the result, then click Commit.")
        return
    if window.placement.surface_tm is None:
        select_cut_faces(window)
        return
    face_ids = ()
    try:
        window.set_workflow_busy("Building cut preview…")
        face_ids = window.placement.selected_cut_faces()
        window.placement.preview_cut(face_ids)
    except Exception as exc:
        _log_cut(window, "Preview Cut", f"{type(exc).__name__}: {exc}", face_ids, error=exc)
    else:
        placement = window.placement
        summary = (f"Generated {placement.cut_connector_faces} connector faces "
                   f"({placement.cut_connector_quads} quads). Review the preview, then click Commit.")
        if placement.cut_lift:
            summary += f" Insert raised {placement.cut_lift:.3f} scene units to clear the target around the opening."
        if placement.cut_normals_corrected:
            summary += f" Corrected orientation on {placement.cut_normals_corrected} insert faces."
        _log_cut(window, "Preview Cut", summary, face_ids)
    finally:
        window.set_workflow_busy(None)


def cancel_kitbash(window):
    if window.placement is None:
        return
    try:
        window.placement.cancel()
    except RuntimeError as exc:
        window.log_message(f"Could not cancel the preview: {exc}", "error")
        return
    window.placement = None
    window.set_placement_active(False)
    window.log_message("Preview cancelled.")


def commit_kitbash(window):
    if window.placement is None:
        return
    placement = window.placement
    cut = window.check_cut.isChecked()
    boolean_mode = _boolean_cut_mode(window)
    if cut and not boolean_mode and window.placement.cut_outline is None:
        preview_surface_cut(window)
        return
    if boolean_mode:
        if placement.surface_target is None:
            pick_surface(window)
            return
        try:
            count = placement.commit_boolean()
        except Exception as exc:
            _log_cut(window, "Commit Boolean Cut", f"{type(exc).__name__}: {exc}", error=exc)
            return
        _log_cut(window, "Commit Boolean Cut", f"Committed an editable Boolean with {count} linked Cutter operand(s).")
    elif cut:
        face_ids = placement.cut_face_ids
        try:
            window.set_workflow_busy("Welding and validating the mesh…")
            placement.commit_surface_cut(face_ids)
        except Exception as exc:
            _log_cut(window, "Commit Cut", f"{type(exc).__name__}: {exc}", face_ids, error=exc)
            return
        finally:
            window.set_workflow_busy(None)
        _log_cut(window, "Commit Cut", "Selected polygons replaced and the insert welded.", face_ids)
    else:
        try:
            placement.commit(collapse=window.check_collapse.isChecked())
        except (RuntimeError, ValueError) as exc:
            window.log_message(f"Commit failed: {exc}", "error")
            return
        window.log_message("Asset committed.")
    window.placement = None
    window.set_placement_active(False)
    _record_recent(window, placement.file_path)


def apply_modifier(window, name, action):
    placement = window.placement
    node = placement.primary_node() if placement else (rt.selection[0] if rt.selection.count else None)
    if node is None:
        window.log_message("Select a geometry object first.", "warn")
        return
    with pymxs.undo(placement is None, f"Open Kitbash: {name}"):
        if name == "Conform":
            surface = placement.target if placement else next(
                (candidate for candidate in rt.selection if candidate != node), None
            )
            success = action(node, surface)
        else:
            success = action(node)
    if success:
        window.log_message(f"{name} added to {node.name}.")
        rt.redrawViews()
    else:
        window.log_message(f"3ds Max could not add {name} to {node.name}.", "error")
