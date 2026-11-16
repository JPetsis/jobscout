"""The window size that survives a restart."""
from __future__ import annotations

import json
from types import SimpleNamespace

from jobscout import app as appmod, geometry


def test_a_missing_file_means_the_default(tmp_path):
    assert geometry.load(tmp_path) == geometry.DEFAULT


def test_the_size_round_trips(tmp_path):
    assert geometry.save(tmp_path, 1440, 900)
    assert geometry.load(tmp_path) == {"width": 1440, "height": 900}
    assert json.loads((tmp_path / "window.json").read_text()) == {"width": 1440, "height": 900}


def test_a_corrupt_file_falls_back_instead_of_crashing(tmp_path):
    (tmp_path / "window.json").write_text("{not json", encoding="utf-8")
    assert geometry.load(tmp_path) == geometry.DEFAULT


def test_an_absurd_size_is_refused(tmp_path):
    """A size remembered on a monitor that is no longer there must not produce a
    window nobody can reach, and the minimum is the window's own."""
    (tmp_path / "window.json").write_text('{"width": 40, "height": 99999}',
                                          encoding="utf-8")
    assert geometry.load(tmp_path) == geometry.DEFAULT
    assert geometry.save(tmp_path, 40, 99999) is False
    assert geometry.load(tmp_path) == geometry.DEFAULT          # unchanged


class _Event:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, fn):
        self.handlers.append(fn)
        return self

    def fire(self, *args):
        for fn in self.handlers:
            fn(*args)


class _Window:
    def __init__(self, width, height):
        self.width, self.height = width, height
        self.events = SimpleNamespace(maximized=_Event(), restored=_Event(),
                                      resized=_Event(), closing=_Event())


def test_a_resize_is_remembered_when_the_window_closes(tmp_path):
    win = _Window(1180, 860)
    appmod._remember_size(win, tmp_path, {"width": 1180, "height": 860})
    win.width, win.height = 1500, 950        # the real window reports the new size
    win.events.resized.fire(1500, 950)
    win.events.closing.fire()
    assert geometry.load(tmp_path) == {"width": 1500, "height": 950}


def test_a_resize_is_saved_without_a_close_event(tmp_path):
    """`closing` does not fire when the app is quit from the macOS menu, so the
    size has to be written when the window is resized, after a short debounce."""
    import time
    win = _Window(1180, 860)
    appmod._remember_size(win, tmp_path, {"width": 1180, "height": 860})
    win.events.resized.fire(1500, 950)
    time.sleep(0.7)                          # the debounce is 0.4s
    assert geometry.load(tmp_path) == {"width": 1500, "height": 950}


def test_the_detail_size_round_trips(tmp_path):
    """No file means no size: the card sizes itself to the advert until it is
    dragged, and a stored default would open every advert at a fixed height."""
    assert geometry.load_detail(tmp_path) == {}
    assert geometry.save_detail(tmp_path, 800, 600)
    assert geometry.load_detail(tmp_path) == {"width": 800, "height": 600}


def test_the_detail_size_refuses_a_card_too_small(tmp_path):
    assert geometry.save_detail(tmp_path, 100, 100) is False
    (tmp_path / "detail.json").write_text('{"width": 10, "height": 10}',
                                          encoding="utf-8")
    assert geometry.load_detail(tmp_path) == {}


def test_the_window_and_the_card_keep_their_own_files(tmp_path):
    """Two writers of one file lose updates; the card is resized while the
    window may be resized too."""
    assert geometry.save(tmp_path, 1200, 900)
    assert geometry.save_detail(tmp_path, 800, 600)
    assert geometry.load(tmp_path) == {"width": 1200, "height": 900}
    assert geometry.load_detail(tmp_path) == {"width": 800, "height": 600}
