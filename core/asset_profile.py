"""Portable surface-placement settings stored alongside an asset."""

from __future__ import annotations

from dataclasses import dataclass
import json

from .config_manager import write_json

AXES = {
    "+X": (1, 0, 0), "-X": (-1, 0, 0),
    "+Y": (0, 1, 0), "-Y": (0, -1, 0),
    "+Z": (0, 0, 1), "-Z": (0, 0, -1),
}


@dataclass(frozen=True)
class AssetProfile:
    contact: tuple[float, float, float] | None = None
    outward: str = "+Z"
    scale: float = 1.0
    tags: tuple[str, ...] = ()


def profile_path(asset_path):
    return str(asset_path) + ".openkitbash.json"


def normalize_tags(values):
    tags = {}
    for value in values:
        if isinstance(value, str) and (label := value.strip()):
            tags.setdefault(label.casefold(), label)
    return tuple(tags.values())


def read_profile(asset_path):
    try:
        with open(profile_path(asset_path), encoding="utf-8-sig") as file:
            data = json.load(file)
    except (OSError, ValueError):
        return AssetProfile()
    if not isinstance(data, dict):
        return AssetProfile()

    point = data.get("contact")
    if (isinstance(point, list) and len(point) == 3
            and all(type(value) in (int, float) and -1e9 <= value <= 1e9 for value in point)):
        contact = tuple(point)
    else:
        contact = None
    outward = data.get("outward")
    if not isinstance(outward, str) or outward not in AXES:
        outward = "+Z"
    scale = data.get("scale")
    if type(scale) not in (int, float) or not 0.001 <= scale <= 1000:
        scale = 1.0
    tags = data.get("tags")
    return AssetProfile(contact, outward, scale, normalize_tags(tags) if isinstance(tags, list) else ())


def save_profile(asset_path, profile):
    write_json(profile_path(asset_path), {
        "version": 1,
        "contact": profile.contact,
        "outward": profile.outward,
        "scale": profile.scale,
        "tags": profile.tags,
    })
