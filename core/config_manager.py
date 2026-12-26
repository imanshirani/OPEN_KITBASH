
import json
import os
from tempfile import NamedTemporaryFile

from . import constants

DEFAULT_CONFIG = {
    "library_path": "",
    "auto_scale": True,
    "auto_conform": True,
}


def load_config():
    config = {**DEFAULT_CONFIG, "favorites": [], "recent": []}
    path = constants.CONFIG_PATH
    if not os.path.isfile(path):
        path = constants.BUNDLED_CONFIG_PATH
    try:
        with open(path, encoding="utf-8-sig") as file:
            data = json.load(file)
    except (OSError, ValueError):
        return config

    if isinstance(data, dict):
        config.update(data)
    if not isinstance(config["library_path"], str):
        config["library_path"] = DEFAULT_CONFIG["library_path"]
    for name in ("favorites", "recent"):
        paths = config[name]
        config[name] = [path for path in paths if isinstance(path, str) and path] if isinstance(paths, list) else []
    return config


def save_config(data):
    os.makedirs(os.path.dirname(constants.CONFIG_PATH), exist_ok=True)
    write_json(constants.CONFIG_PATH, data)


def write_json(path, data):
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=os.path.dirname(path),
                                prefix=".openkitbash-", suffix=".tmp", delete=False) as file:
            temporary = file.name
            json.dump(data, file, indent=4, ensure_ascii=False)
            file.write("\n")
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary and os.path.exists(temporary):
            os.remove(temporary)
