"""The window's size, remembered between runs.

The window used to open at 1180x860 every time, whatever size it had when it was
closed, which is the one setting a desktop app is expected to keep without being
asked. It lives next to the workspace, not inside it: every profile shares one
window, and switching profile must not resize it.
"""
from __future__ import annotations

import json
from pathlib import Path

from .cfgwrite import write_atomic

FILE_NAME = "window.json"
DETAIL_NAME = "detail.json"
DETAIL_DEFAULT = {"width": 920, "height": 760}
DETAIL_MIN = {"width": 480, "height": 360}
DEFAULT = {"width": 1180, "height": 860}
#: The window cannot go below its own minimum, and a size recorded on a monitor
#: that is no longer plugged in must not produce a window nobody can reach.
MIN = {"width": 820, "height": 560}
MAX = {"width": 6000, "height": 4000}


def _size(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _sane(width: int, height: int) -> bool:
    return (MIN["width"] <= width <= MAX["width"]
            and MIN["height"] <= height <= MAX["height"])


def path(base: Path) -> Path:
    return Path(base) / FILE_NAME


def load(base: Path) -> dict:
    """The size to open with. A missing, corrupt or absurd file is the default.

    Never raises: a window that cannot read its size must still open.
    """
    try:
        data = json.loads(path(base).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return dict(DEFAULT)
    if not isinstance(data, dict):
        return dict(DEFAULT)
    width, height = _size(data.get("width")), _size(data.get("height"))
    if not _sane(width, height):
        return dict(DEFAULT)
    return {"width": width, "height": height}


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_detail(base: Path) -> dict:
    """The stored size of the advert card, or {} when none has been stored.

    Its own file: the card is resized while the window may be resized too, and
    two writers of one file lose updates. Empty is meaningful -- the card sizes
    itself to its content until the user drags it, and a short advert must not
    open into a mostly empty window because a default was written to disk.
    """
    data = _read(path(base).with_name(DETAIL_NAME))
    width, height = _size(data.get("width")), _size(data.get("height"))
    if width < DETAIL_MIN["width"] or height < DETAIL_MIN["height"]:
        return {}
    return {"width": width, "height": height}


def save_detail(base: Path, width, height) -> bool:
    width, height = _size(width), _size(height)
    if width < DETAIL_MIN["width"] or height < DETAIL_MIN["height"]:
        return False
    try:
        write_atomic(path(base).with_name(DETAIL_NAME),
                     json.dumps({"width": width, "height": height}))
    except OSError:
        return False
    return True


def save(base: Path, width, height) -> bool:
    """Remember the size. Returns whether it was written.

    A failed write is not worth a dialog on the way out: the next start falls
    back to the default, which is exactly where the app was before this file
    existed.
    """
    width, height = _size(width), _size(height)
    if not _sane(width, height):
        return False
    try:
        write_atomic(path(base), json.dumps({"width": width, "height": height}))
    except OSError:
        return False
    return True
