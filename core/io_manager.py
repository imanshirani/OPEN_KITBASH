
import os
from pathlib import PureWindowsPath
from tempfile import TemporaryDirectory

import pymxs

from .asset_profile import profile_path, read_profile

rt = pymxs.runtime
ASSET_EXTENSIONS = (".max", ".fbx", ".obj")
_TEMP_PREFIX = ".openkitbash-"


def path_key(path):
    return os.path.normcase(os.path.realpath(path))


def library_path(root, relative="."):
    if not root or not os.path.isdir(root):
        raise ValueError("Choose an existing library folder in Settings.")
    root = os.path.realpath(root)
    result = os.path.abspath(os.path.join(root, relative))
    resolved = path_key(result)
    if os.path.commonpath([path_key(root), resolved]) != path_key(root):
        raise ValueError("Choose a location inside the library.")
    return result


def valid_name(name):
    name = name.strip()
    if (not name or name.endswith(".") or name.startswith(_TEMP_PREFIX)
            or any(char in '<>:"/\\|?*' or ord(char) < 32 for char in name)
            or PureWindowsPath(name).is_reserved()):
        raise ValueError("Enter a valid Windows file or folder name.")
    return name


def has_shared_thumbnail(file_path):
    base, extension = os.path.splitext(file_path)
    return any(other != extension.lower() and os.path.isfile(base + other)
               for other in ASSET_EXTENSIONS)


def thumbnail_path(file_path, for_write=False):
    specific = file_path + ".jpg"
    legacy = os.path.splitext(file_path)[0] + ".jpg"
    if os.path.isfile(specific):
        return specific
    if for_write and (has_shared_thumbnail(file_path)
                      or (not os.path.isfile(file_path) and os.path.exists(legacy))):
        return specific
    return legacy


def get_library_structure(root_path):
    if not root_path or not os.path.isdir(root_path):
        return {}

    root_path = os.path.realpath(root_path)
    structure = {}
    for root, dirs, files in os.walk(root_path):
        dirs[:] = sorted((
            name for name in dirs
            if not name.startswith(_TEMP_PREFIX)
            and path_key(os.path.realpath(os.path.join(root, name))) == os.path.normcase(os.path.join(root, name))
        ), key=str.casefold)
        models = []
        folder = os.path.relpath(root, root_path)
        names = {name.casefold() for name in files}
        for file in sorted(files, key=str.casefold):
            extension = os.path.splitext(file)[1].lower()
            if extension in ASSET_EXTENSIONS:
                full_path = os.path.join(root, file)
                models.append({
                    "max": full_path,
                    "thumb": thumbnail_path(full_path),
                    "ext": extension,
                    "folder": folder,
                    "tags": (read_profile(full_path).tags
                             if profile_path(file).casefold() in names else ()),
                })
        structure[folder] = models
    return structure


def generate_thumbnail(thumb_output_path):
    bitmap = None
    try:
        destination = os.path.abspath(thumb_output_path)
        with TemporaryDirectory(prefix=_TEMP_PREFIX, dir=os.path.dirname(destination)) as work_dir:
            temp_path = os.path.join(work_dir, os.path.basename(destination))
            if rt.selection.count > 0:
                rt.execute("max zoomext sel")
            else:
                rt.execute("max tool zoomextents")
            rt.completeRedraw()

            bitmap = rt.gw.getViewportDib()
            bitmap.filename = temp_path.replace("\\", "/")
            rt.save(bitmap)
            rt.free(bitmap)
            bitmap = None
            if not os.path.isfile(temp_path) or not os.path.getsize(temp_path):
                return False
            os.replace(temp_path, destination)
        return True
    except Exception as exc:
        print(f"Could not generate thumbnail: {exc}")
        return False
    finally:
        if bitmap is not None:
            try:
                rt.free(bitmap)
            except RuntimeError as exc:
                print(f"Could not release viewport bitmap: {exc}")


def save_asset(nodes, asset_path):
    if os.path.exists(asset_path):
        raise FileExistsError("An asset with that name already exists.")
    folder = os.path.dirname(asset_path)
    with TemporaryDirectory(prefix=_TEMP_PREFIX, dir=folder) as work_dir:
        asset_temp = os.path.join(work_dir, os.path.basename(asset_path))
        success = rt.saveNodes(nodes, asset_temp.replace("\\", "/"))
        if success is False or not os.path.isfile(asset_temp) or not os.path.getsize(asset_temp):
            raise RuntimeError("3ds Max could not save the selected nodes.")

        image_temp = os.path.join(work_dir, "preview.jpg")
        has_thumbnail = generate_thumbnail(image_temp)
        image_path = thumbnail_path(asset_path, for_write=True)
        # Same-volume rename refuses to replace an existing file on Windows.
        os.rename(asset_temp, asset_path)
        if has_thumbnail:
            try:
                os.rename(image_temp, image_path)
            except OSError as exc:
                print(f"Asset saved; thumbnail could not be saved: {exc}")
                return False
        return has_thumbnail
