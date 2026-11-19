"""Tests for the desktop shell's platform guards and scan job.

These run on macOS, so the Windows/Linux branches are exercised by patching
`sys.platform` rather than by being on the platform. That is the point: the
whole reason these checks exist is that a user on the *other* platform finds
out at launch, and a guard that only works on the platform it guards is untested.
"""
import re
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import threading
import time

import pytest

from jobscout import app as appmod


# --- platform guards -------------------------------------------------------


class _EventStub:
    """Stands in for a pywebview event: `+=` must accept a handler."""

    def __iadd__(self, handler):
        return self


class _WindowStub:
    """What main() gets back from create_window, without a GUI."""

    def __init__(self):
        self.events = types.SimpleNamespace(resized=_EventStub(),
                                            closing=_EventStub())


def test_webview2_check_is_a_noop_off_windows(monkeypatch):
    """On macOS/Linux there is no winreg, and the check must not fire."""
    monkeypatch.setattr(appmod.sys, "platform", "darwin")
    appmod._check_backend()                        # must not raise
    assert appmod._has_webview2() is True          # no winreg -> assume present


def test_windows_without_webview2_fails_with_a_fixable_message(monkeypatch):
    """The dialog is mocked: on Windows the real MessageBoxW blocks the runner
    forever, which is exactly how this test hung the 0.6.0 build."""
    shown = []
    monkeypatch.setattr(appmod.sys, "platform", "win32")
    monkeypatch.setattr(appmod, "_has_webview2", lambda: False)
    monkeypatch.setattr(appmod, "_webview2_bootstrapper", lambda: None)
    monkeypatch.setattr(appmod, "_tell_windows", shown.append)
    with pytest.raises(SystemExit) as e:
        appmod._check_backend()
    msg = str(e.value)
    assert "WebView2" in msg
    assert appmod.WEBVIEW2_URL in msg              # the user is told where to go
    assert "Evergreen" in msg
    assert shown == [msg], "a windowed build has no console; the box must say it"


def test_windows_with_webview2_passes(monkeypatch):
    monkeypatch.setattr(appmod.sys, "platform", "win32")
    monkeypatch.setattr(appmod, "_has_webview2", lambda: True)
    appmod._check_backend()                        # must not raise


def test_linux_without_a_backend_fails_with_the_pip_extra(monkeypatch):
    """Hiding the modules is deterministic on every platform.

    The old version patched `builtins.__import__`, which `importlib` does not
    use, so on the Linux runner it read the real Qt (present, but missing libEGL
    there) and asserted a message about a different problem.
    """
    monkeypatch.setattr(appmod.sys, "platform", "linux")
    monkeypatch.setitem(sys.modules, "qtpy", None)
    monkeypatch.setitem(sys.modules, "gi", None)
    with pytest.raises(SystemExit) as e:
        appmod._check_backend()
    assert "pywebview[qt]" in str(e.value)


def test_the_root_warning_does_not_crash_where_geteuid_is_missing(monkeypatch):
    """Windows has no os.geteuid, and the tests fake the Linux branch there."""
    monkeypatch.setattr(appmod.sys, "platform", "linux")
    monkeypatch.setitem(sys.modules, "qtpy", None)
    monkeypatch.setitem(sys.modules, "gi", None)
    monkeypatch.delattr(appmod.os, "geteuid", raising=False)
    with pytest.raises(SystemExit) as e:
        appmod._check_backend()
    assert "pywebview[qt]" in str(e.value)


def test_linux_with_qt_passes(monkeypatch):
    """A backend that imports cleanly must satisfy the check.

    QtWebEngine is part of the check because it is the import pywebview itself
    performs: a Qt without it can import and still not draw a window.
    """
    import types

    monkeypatch.setattr(appmod.sys, "platform", "linux")
    monkeypatch.setitem(sys.modules, "qtpy", types.ModuleType("qtpy"))
    monkeypatch.setitem(sys.modules, "qtpy.QtWebEngineWidgets",
                        types.ModuleType("qtpy.QtWebEngineWidgets"))
    appmod._check_backend()                        # must not raise


def test_linux_without_qtwebengine_names_it(monkeypatch):
    """A fake Qt that lacks WebEngine must not pass silently."""
    import types

    monkeypatch.setattr(appmod.sys, "platform", "linux")
    monkeypatch.setitem(sys.modules, "qtpy", types.ModuleType("qtpy"))
    with pytest.raises(SystemExit) as e:
        appmod._check_backend()
    assert "Qt WebEngine" in str(e.value)


# --- the scan job ----------------------------------------------------------

def test_scan_job_reports_a_start_failure_instead_of_raising(monkeypatch, tmp_path):
    """Two clicks on Scan must not start two scans, and must not explode."""
    cfg = type("C", (), {"root": tmp_path, "enabled": [], "prefs": {}})()

    job = appmod.ScanJob(cfg)
    monkeypatch.setattr(job, "_run", lambda only, force=False: time.sleep(0.4))
    assert job.start()["started"] is True
    second = job.start()
    assert second["started"] is False
    assert "already running" in second["reason"]
    job._thread.join(timeout=3)


def test_scan_job_passes_only_through_as_a_tuple(monkeypatch, tmp_path):
    """The bug this guards: args=(only or set()) is a set, not a tuple, so the
    worker thread died instantly with 'missing 1 required positional argument'."""
    cfg = type("C", (), {"root": tmp_path, "enabled": [], "prefs": {}})()
    job = appmod.ScanJob(cfg)
    seen = []

    def fake_run(only, force=False):
        seen.append((only, force))

    monkeypatch.setattr(job, "_run", fake_run)
    job.start({"nodesk", "wwr"})
    job._thread.join(timeout=3)
    # the real _run clears `running` in its finally; this fake does not, so the
    # only meaningful assertion is that the set arrived as ONE argument
    assert seen == [({"nodesk", "wwr"}, False)]


def test_scan_job_defaults_to_an_empty_set(monkeypatch, tmp_path):
    cfg = type("C", (), {"root": tmp_path, "enabled": [], "prefs": {}})()
    job = appmod.ScanJob(cfg)
    seen = []
    monkeypatch.setattr(job, "_run", lambda only, force=False: seen.append((only, force)))
    job.start()
    job._thread.join(timeout=3)
    assert seen == [(set(), False)]


def test_scan_job_drains_events_once(tmp_path):
    """Draining (not replaying) is what keeps the payload bounded."""
    cfg = type("C", (), {"root": tmp_path, "enabled": [], "prefs": {}})()
    job = appmod.ScanJob(cfg)
    job.events.extend([{"kind": "a"}, {"kind": "b"}])
    first = job.drain()
    assert [e["kind"] for e in first["events"]] == ["a", "b"]
    assert job.drain()["events"] == []              # consumed, not replayed


def test_scan_job_event_buffer_is_capped(tmp_path):
    cfg = type("C", (), {"root": tmp_path, "enabled": [], "prefs": {}})()
    job = appmod.ScanJob(cfg)
    for i in range(6000):
        job._emit({"kind": "x", "i": i})
    assert len(job.events) == 5000


def test_scan_job_cancel_when_idle_is_not_an_error(tmp_path):
    cfg = type("C", (), {"root": tmp_path, "enabled": [], "prefs": {}})()
    job = appmod.ScanJob(cfg)
    res = job.cancel()
    assert res["cancelled"] is False
    assert "nothing running" in res["reason"]


def test_scan_job_records_an_error_instead_of_dying_silently(monkeypatch, tmp_path):
    cfg = type("C", (), {"root": tmp_path, "enabled": [], "prefs": {}})()
    job = appmod.ScanJob(cfg)

    def boom(*a, **k):
        raise RuntimeError("no network")

    monkeypatch.setattr(appmod.scanner, "scan", boom)
    monkeypatch.setattr(appmod.dbm, "connect", lambda *a, **k: _FakeConn())
    job.start()
    for _ in range(50):
        time.sleep(0.02)
        if not job.running:
            break
    assert job.error and "no network" in job.error
    assert job.running is False
    assert job.drain()["error"] == job.error


class _FakeConn:
    def execute(self, *a, **k):
        return self

    def close(self):
        pass


# --- first-run failures must be VISIBLE ------------------------------------

def test_the_result_ceiling_comes_from_the_setting_not_from_the_page(ws, monkeypatch):
    """The window used to ask for exactly 400 rows, from a constant in the page.

    On a real store that was 400 of 1,294 matches, sorted by score -- and 59 of
    the 71 freshest postings were simply not in the payload. The count now comes
    from `preferences.max_results`, and 0 means no ceiling at all.
    """
    from jobscout import api
    from jobscout.config import load_config
    from jobscout.models import Posting
    from jobscout.score import score_posting
    from jobscout import db as dbm

    cfg = load_config()
    # the grid asks for rows at or above min_score, so a test row has to clear it
    api.write_setting(cfg.path, "preferences.min_score", 0)
    conn = dbm.connect(cfg.root / "jobscout.db")
    run = dbm.start_run(conn)
    prefs = {"title_terms": ["entwickler"], "title_boost": 3}
    for i in range(5):
        p = Posting(source="greenhouse", title="Softwareentwickler",
                    company=f"C{i}", location="Berlin",
                    url=f"https://g/{i}", external_id=str(i))
        dbm.upsert(conn, p, score_posting(prefs, p), run, "2026-10-01T09:00:00+00:00")
    conn.close()

    assert len(appmod.JsApi().matches()) == 5, "the default covers a small board"

    api.write_setting(cfg.path, "preferences.max_results", 2)
    assert len(appmod.JsApi().matches()) == 2, "the setting is what decides"

    api.write_setting(cfg.path, "preferences.max_results", 0)
    assert len(appmod.JsApi().matches()) == 5, "0 means no ceiling"


def test_the_result_ceiling_is_refused_outside_its_range(ws):
    from jobscout import api
    from jobscout.config import load_config
    with pytest.raises(ValueError, match="must be between 0 and 200000"):
        api.write_setting(load_config().path, "preferences.max_results", -1)


def test_the_rail_holds_the_views_and_the_header_holds_the_work():
    """Asked for a left rail with the settings, the theme switch and the second
    group, with the scan group still immediately available. A view has a name
    and a place, so it lives in a column; Scan and Check stay in the header
    because they are what the window does."""
    base = Path(__file__).resolve().parents[1] / "jobscout" / "web"
    page = (base / "index.html").read_text(encoding="utf-8")
    css = (base / "styles.css").read_text(encoding="utf-8")
    rail = page.split('<aside class="rail"', 1)[1].split("</aside>", 1)[0]
    head = page.split('<header class="bar">', 1)[1].split("</header>", 1)[0]

    # The wordmark, then the profile menu: everything below is read in that
    # profile.
    assert 'class="rail-brand"' in rail and "jobscout" in rail
    assert 'id="profile-btn"' in rail and 'id="profile-name"' in rail
    assert rail.index('class="rail-brand"') < rail.index('id="profile-btn"')
    assert rail.index('id="profile-btn"') < rail.index('id="matches-btn"')

    # Views, in the order asked for: Pay before Applications.
    for key in ("matches-btn", "pay-btn", "apps-btn", "shortlists-btn"):
        assert 'id="%s"' % key in rail, key
    assert rail.index('id="pay-btn"') < rail.index('id="apps-btn"')

    # Settings and Sources are the workspace group, below the views.
    assert 'id="settings-btn"' in rail and 'id="sources-btn"' in rail
    assert rail.index('id="shortlists-btn"') < rail.index('id="settings-btn"')
    assert rail.index('id="settings-btn"') < rail.index('id="sources-btn"')

    # The work stays in the header, immediately available; the views do not.
    assert 'id="scan-btn"' in head and 'id="check-btn"' in head
    assert 'id="pay-btn"' not in head and 'id="apps-btn"' not in head
    assert 'id="settings-btn"' not in head

    # The selector is a menu, not the overlay: the full picker belongs to the
    # path through Settings.
    assert 'aria-haspopup="menu"' in rail
    menu = page.split('id="profile-menu"', 1)[1].split(">", 1)[0]
    assert 'role="menu"' in menu
    js = (base / "app.js").read_text(encoding="utf-8")
    assert "$('profile-btn').addEventListener('click', openProfileMenu)" in js
    assert "function openProfileMenu()" in js
    assert "openPicker(st)" in js, "Settings keeps the full screen"

    # And the rail is a real column, not a restyled row.
    assert ".rail {" in css and ".rail-item" in css and ".workspace" in css
    assert ".rail-item.on" in css and ".rail-theme" in css
    # the scheme is three squares in the rail, not the header's segmented track
    assert 'class="rail-theme"' in rail
    assert 'class="seg theme"' not in rail


def test_the_window_does_not_ask_for_a_fixed_number(ws):
    """A constant in the page would quietly become the ceiling again."""
    js = (Path(__file__).resolve().parent.parent / "jobscout" / "web" / "app.js").read_text(encoding="utf-8")
    assert "pywebview.api.matches()" in js
    assert "pywebview.api.matches(400)" not in js
    assert "matches loaded" in js, "the footer must be able to say the list was cut"


# --- looking after itself --------------------------------------------------

def _set_last_run(ws, *, started, finished="__same__"):
    """Backdate the newest run, since start_run/finish_run always use now."""
    from jobscout import db as dbm
    from jobscout.config import load_config
    cfg = load_config()
    conn = dbm.connect(cfg.root / "jobscout.db")
    rid = dbm.start_run(conn)
    done = started if finished == "__same__" else finished
    conn.execute("UPDATE runs SET started_at=?, finished_at=? WHERE id=?",
                 (started, done, rid))
    conn.commit()
    conn.close()
    return cfg


def _fake_scan_started(monkeypatch):
    calls = []
    monkeypatch.setattr(appmod.JsApi, "start_scan",
                        lambda self, only="", force=True: calls.append(only) or {"started": True})
    return calls


def test_it_looks_for_new_openings_on_open_when_the_last_look_is_old(ws, monkeypatch):
    """Everything time-based here is inert without regular scans."""
    calls = _fake_scan_started(monkeypatch)
    _set_last_run(ws, started="2026-10-01T09:00:00+00:00")

    out = appmod.JsApi().boot_scan()
    assert out["started"] is True and out["auto"] is True
    assert calls == [""], "it scans everything, not one source"


def test_a_recent_scan_is_left_alone(ws, monkeypatch):
    _fake_scan_started(monkeypatch)
    now = datetime.now(timezone.utc)
    _set_last_run(ws, started=(now - timedelta(hours=3)).isoformat(timespec="seconds"))

    out = appmod.JsApi().boot_scan()
    assert out["started"] is False
    assert "3." in out["reason"] or "2." in out["reason"], out["reason"]


def test_the_setting_can_turn_automatic_scans_off(ws, monkeypatch):
    calls = _fake_scan_started(monkeypatch)
    from jobscout import api
    from jobscout.config import load_config
    api.write_setting(load_config().path, "preferences.scan_if_older_hours", 0)

    out = appmod.JsApi().boot_scan()
    assert out["started"] is False
    assert "off" in out["reason"]
    assert calls == [], "and the button is still the way to scan"


def test_a_scan_never_starts_before_the_profile_is_chosen(ws, monkeypatch):
    """A profile is a whole workspace: scanning before the picker is answered
    would fill whichever one happened to be current."""
    calls = _fake_scan_started(monkeypatch)
    _set_last_run(ws, started="2026-10-01T09:00:00+00:00")

    api_obj = appmod.JsApi()
    api_obj._picker_shown = True                 # what launch() sets
    out = api_obj.boot_scan()
    assert out["started"] is False
    assert "pick a profile" in out["reason"]
    assert calls == []


def test_an_interrupted_scan_counts_as_stale(ws, monkeypatch):
    """finished_at NULL means the app went away mid-scan: look again rather than
    assume the boards were covered."""
    calls = _fake_scan_started(monkeypatch)
    _set_last_run(ws, started="2026-10-01T09:00:00+00:00", finished=None)

    assert appmod.JsApi().boot_scan()["started"] is True
    assert calls == [""]


def test_an_unreadable_timestamp_scans_rather_than_assuming(ws, monkeypatch):
    calls = _fake_scan_started(monkeypatch)
    _set_last_run(ws, started="not a timestamp")

    assert appmod.JsApi().boot_scan()["started"] is True
    assert calls == [""]


def test_the_header_says_what_the_last_scan_brought_in(ws):
    """A run number answers nothing: when and what arrived is the question."""
    js = (Path(__file__).resolve().parent.parent / "jobscout" / "web" / "app.js").read_text(encoding="utf-8")
    assert "function scanLine(" in js
    assert "function timeAgo(" in js
    assert "maybeAutoScan()" in js, "the window never asks to scan"
    assert "pywebview.api.boot_scan()" in js


def test_a_missing_config_is_made_rather_than_announced(monkeypatch, tmp_path):
    """A windowed build has no console, and no `jobscout init` either: telling
    somebody to run a command their download does not contain is a dead end.
    The window makes the workspace instead, and the app opens."""
    calls = {}

    class FakeWebview:
        @staticmethod
        def create_window(title, **kw):
            calls["title"] = title
            calls["html"] = kw.get("html", "")
            calls["url"] = kw.get("url")

        @staticmethod
        def start(*a, **k):
            calls["started"] = True

    home = tmp_path / "home"
    monkeypatch.setenv("JOBSCOUT_HOME", str(home))
    monkeypatch.setattr(appmod.sys, "platform", "darwin")
    monkeypatch.setattr(appmod.backupmod, "default_destination",
                        lambda: tmp_path / "no-backups-here")

    real_jsapi = appmod.JsApi
    seen = []

    def boom_once():
        # The first attempt is what a fresh machine does; the second uses the
        # REAL JsApi, so the test proves the workspace it created is enough.
        seen.append(1)
        if len(seen) == 1:
            raise SystemExit("no config found at /home/x/.jobscout/config.yaml\n"
                             "run: jobscout init")
        return real_jsapi()

    monkeypatch.setattr(appmod, "JsApi", boom_once)
    monkeypatch.setitem(sys.modules, "webview", FakeWebview)

    rc = appmod.main()
    assert rc == 0, "a fresh machine must end up in the app, not in a message"
    assert calls.get("started") is True           # a window was actually shown
    assert calls["url"] and calls["url"].endswith("index.html")
    assert calls["html"] == ""
    assert (home / "config.yaml").is_file()


def test_the_error_page_escapes_html(monkeypatch):
    """The message contains a path; a path can contain angle brackets."""
    calls = {}

    class FakeWebview:
        @staticmethod
        def create_window(title, **kw):
            calls["html"] = kw.get("html", "")

        @staticmethod
        def start(*a, **k):
            pass

    appmod._show_fatal(FakeWebview, "no config at <script>alert(1)</script>")
    assert "<script>alert(1)</script>" not in calls["html"]
    assert "&lt;script&gt;" in calls["html"]


def test_happy_path_still_passes_the_api_object(monkeypatch, tmp_path):
    """The config-missing guard must not swallow the normal startup path."""
    calls = {}
    # not a bare object(): main() attaches the window list to the api object so
    # quit() can close it for the updater helper
    sentinel = types.SimpleNamespace()

    class FakeWebview:
        @staticmethod
        def create_window(title, **kw):
            calls["js_api"] = kw.get("js_api")
            calls["url"] = kw.get("url")

        @staticmethod
        def start(*a, **k):
            pass

    monkeypatch.setattr(appmod.sys, "platform", "darwin")
    monkeypatch.setattr(appmod, "JsApi", lambda: sentinel)
    monkeypatch.setitem(sys.modules, "webview", FakeWebview)

    assert appmod.main() == 0
    assert calls["js_api"] is sentinel
    assert calls["url"].endswith("index.html")


# --- the front-end's hidden-element contract -------------------------------
#
# `hidden` is honoured through a BROWSER stylesheet rule, and any author
# `display` declaration outranks it. `.pane`, `.scanbar` and `.empty` all set
# `display`, so without the [hidden] override those elements are permanently
# painted no matter what the attribute says: the Settings pane sat open on
# launch, empty (because openSettings() had never run), and its close button
# toggled an attribute that did nothing. These tests are static and fast on
# purpose -- the bug is a missing line of CSS, not a runtime condition.

WEB = appmod.WEB


def test_stylesheet_overrides_display_so_hidden_actually_hides():
    css = (WEB / "styles.css").read_text(encoding="utf-8")
    rule = re.search(r"\[hidden\]\s*\{[^}]*display:\s*none", css)
    assert rule, (
        "styles.css must contain `[hidden] { display: none !important; }`. "
        "Without it, every element that sets `display` ignores the hidden "
        "attribute and stays on screen.")


def test_hidden_rule_comes_before_the_component_rules():
    """Order is not what makes it win (it uses !important) but keeping it at the
    top is what stops someone 'tidying' it away as a duplicate of a later
    rule."""
    css = (WEB / "styles.css").read_text(encoding="utf-8")
    hidden_at = css.index("[hidden]")
    for cls in (".pane {", ".scanbar {", ".empty {"):
        assert hidden_at < css.index(cls), f"{cls} should come after [hidden]"


def test_every_element_that_sets_display_and_hidden_has_the_override():
    """The specific combination that broke: a class in index.html that uses the
    hidden attribute, whose stylesheet rule sets display."""
    html = (WEB / "index.html").read_text(encoding="utf-8")
    css = (WEB / "styles.css").read_text(encoding="utf-8")
    assert "[hidden]" in css, "the override must exist for any of this to hold"

    # every class carrying `hidden` in the markup
    hidden_classes = set(re.findall(r'class="([^"]+)"[^>]*\shidden', html))
    flat = {c for group in hidden_classes for c in group.split()}
    assert flat, "expected some elements to start hidden"

    display_classes = set(re.findall(r"\.([a-z-]+)\s*\{[^}]*display:", css))
    clash = flat & display_classes
    assert clash, "sanity: this is meant to catch the real overlap"
    # the override is global, so the clash is covered; assert it is present
    assert re.search(r"\[hidden\]\s*\{[^}]*display:\s*none\s*!important", css), (
        f"classes {sorted(clash)} set display, so the global [hidden] override "
        "must be !important")


def test_panes_start_hidden_in_the_markup():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    for pane in ("detail", "settings", "scrim", "scan-bar"):
        assert re.search(rf'id="{pane}"[^>]*\shidden', html), (
            f"#{pane} must start with the hidden attribute")


# --- threading sanity ------------------------------------------------------

def test_two_connections_to_one_file_are_fine(tmp_path):
    """The scan uses its own connection on purpose; prove that is safe."""
    import sqlite3

    db = tmp_path / "t.db"
    c1 = sqlite3.connect(str(db), check_same_thread=False)
    c2 = sqlite3.connect(str(db), check_same_thread=False)
    c1.execute("CREATE TABLE t (x INTEGER)")
    c1.commit()
    errors = []

    def writer():
        try:
            for i in range(50):
                c2.execute("INSERT INTO t VALUES (?)", (i,))
                c2.commit()
        except Exception as e:                                    # noqa: BLE001
            errors.append(e)

    def reader():
        try:
            for _ in range(50):
                c1.execute("SELECT COUNT(*) FROM t").fetchone()
        except Exception as e:                                    # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=writer), threading.Thread(target=reader)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=10)
    assert not errors, errors


# --- the first-run restore offer -------------------------------------------
#
# Reproduces the state a user lands in after their workspace is removed: an
# empty ~/.jobscout and a backup sitting in ~/jobscout-backups. The app used to
# say only "no config found, run jobscout init" and never connect the two.

def _fake_backup(tmp_path, postings=3):
    import sqlite3 as _sq
    from jobscout import backup as _bk
    src_ws = tmp_path / "src"
    (src_ws / "reports").mkdir(parents=True)
    (src_ws / "config.yaml").write_text("# documented\npreferences:\n  min_score: 6\n")
    conn = _sq.connect(str(src_ws / "jobscout.db"))
    conn.execute("CREATE TABLE postings (id INTEGER PRIMARY KEY, title TEXT, "
                 "score REAL, filtered INTEGER DEFAULT 0, dup_of INTEGER, status TEXT)")
    conn.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY, started_at TEXT)")
    for i in range(postings):
        conn.execute("INSERT INTO postings (title, score, status) VALUES (?,?,?)",
                     (f"job {i}", 9.0, "saved" if i == 0 else "new"))
    conn.execute("INSERT INTO runs (started_at) VALUES ('2026-01-01T00:00:00')")
    conn.commit()
    conn.close()
    return _bk.backup(src_ws, tmp_path / "backups")["archive"]


def test_restore_offer_lists_backups_with_what_they_hold(tmp_path):
    arc = _fake_backup(tmp_path, postings=3)
    offer = appmod.RestoreOffer(tmp_path / "empty", [{"path": arc}])
    info = offer.info()
    assert len(info["backups"]) == 1
    b = info["backups"][0]
    assert b["name"] == arc.name
    assert b["postings"] == 3
    assert b["marked"] == 1
    assert b["created"]


def test_restore_offer_actually_restores(tmp_path):
    arc = _fake_backup(tmp_path, postings=4)
    root = tmp_path / "empty"
    offer = appmod.RestoreOffer(root, [{"path": arc}])
    res = offer.restore(str(arc))
    assert res["ok"] is True
    assert res["counts"]["postings"] == 4
    assert (root / "config.yaml").exists()
    assert offer.done is True


def test_restore_offer_reports_failure_instead_of_raising(tmp_path):
    offer = appmod.RestoreOffer(tmp_path / "empty",
                                [{"path": tmp_path / "gone.tar.gz"}])
    res = offer.restore("")
    assert res["ok"] is False
    assert "error" in res


def test_main_offers_a_restore_when_the_workspace_is_empty(tmp_path, monkeypatch):
    """The whole point: a fresh workspace plus an existing backup must produce
    an offer, not a dead end."""
    arc = _fake_backup(tmp_path, postings=2)
    created = {"windows": []}

    class FakeWebview:
        @staticmethod
        def create_window(title, **kw):
            created["windows"].append(kw)
            return _WindowStub()

        @staticmethod
        def start(*a, **k):
            created["started"] = True

    monkeypatch.setattr(appmod.sys, "platform", "darwin")
    monkeypatch.setattr(appmod, "JsApi",
                        lambda: (_ for _ in ()).throw(SystemExit("no config found")))
    monkeypatch.setattr(appmod.backupmod, "default_destination",
                        lambda: tmp_path / "backups")
    monkeypatch.setenv("JOBSCOUT_HOME", str(tmp_path / "empty"))
    monkeypatch.setitem(sys.modules, "webview", FakeWebview)

    assert appmod.main() == 0
    assert created.get("started") is True
    assert created["windows"], "a window must be shown"
    assert "html" in created["windows"][0], "it is the offer page, not the UI"
    assert "js_api" in created["windows"][0], "the offer needs a bridge"


def test_main_makes_the_workspace_a_first_run_needs(tmp_path, monkeypatch):
    """A downloaded build has no `jobscout init` in it, so the window has to be
    able to create the workspace itself -- and then ask what to call it."""
    created: dict = {"windows": []}
    instances = []

    class FakeJsApi:
        def __init__(self):
            instances.append(self)
            if len(instances) == 1:
                raise SystemExit("no config found at X")

    class FakeWebview:
        @staticmethod
        def create_window(title, **kw):
            created["windows"].append(kw)
            return _WindowStub()

        @staticmethod
        def start(*a, **k):
            created["started"] = True

    monkeypatch.setattr(appmod.sys, "platform", "darwin")
    monkeypatch.setattr(appmod, "JsApi", FakeJsApi)
    monkeypatch.setattr(appmod.backupmod, "default_destination",
                        lambda: tmp_path / "no-backups-here")
    home = tmp_path / "empty"
    monkeypatch.setenv("JOBSCOUT_HOME", str(home))
    monkeypatch.setitem(sys.modules, "webview", FakeWebview)

    assert appmod.main() == 0, "a fresh machine must not be a dead end"
    assert (home / "config.yaml").is_file(), "the workspace must be created"
    assert created["windows"], "a window must be shown"
    assert "url" in created["windows"][0], "it is the app's own UI, not a message"
    assert len(instances) == 2, "once to find out, once after creating it"
    assert instances[1]._first_run is True, "the picker should ask for a name"


def test_main_says_so_when_it_still_cannot_start(tmp_path, monkeypatch):
    """Creating the workspace is not a promise that the app can run, and the
    window must name the SECOND failure, not the one it just fixed."""
    created = {}
    calls = []

    def fake_jsapi():
        calls.append(1)
        raise SystemExit(f"failure number {len(calls)}")

    class FakeWebview:
        @staticmethod
        def create_window(title, **kw):
            created.update(kw)
            return _WindowStub()

        @staticmethod
        def start(*a, **k):
            pass

    monkeypatch.setattr(appmod.sys, "platform", "darwin")
    monkeypatch.setattr(appmod, "JsApi", fake_jsapi)
    monkeypatch.setattr(appmod.backupmod, "default_destination",
                        lambda: tmp_path / "no-backups-here")
    home = tmp_path / "empty"
    monkeypatch.setenv("JOBSCOUT_HOME", str(home))
    monkeypatch.setitem(sys.modules, "webview", FakeWebview)

    assert appmod.main() == 1
    assert "failure number 2" in created.get("html", "")
    assert (home / "config.yaml").is_file(), "it still tried to help first"


def test_main_names_a_workspace_it_cannot_create(tmp_path, monkeypatch):
    """An unwritable home is a real problem and has to be said out loud."""
    created = {}
    blocker = tmp_path / "blocked"
    blocker.write_text("not a directory")

    class FakeWebview:
        @staticmethod
        def create_window(title, **kw):
            created.update(kw)
            return _WindowStub()

        @staticmethod
        def start(*a, **k):
            pass

    monkeypatch.setattr(appmod.sys, "platform", "darwin")
    monkeypatch.setattr(appmod, "JsApi",
                        lambda: (_ for _ in ()).throw(SystemExit("no config found")))
    monkeypatch.setattr(appmod.backupmod, "default_destination",
                        lambda: tmp_path / "no-backups-here")
    monkeypatch.setenv("JOBSCOUT_HOME", str(blocker))
    monkeypatch.setitem(sys.modules, "webview", FakeWebview)

    assert appmod.main() == 1
    assert "could not create it" in created.get("html", "")


# --- profiles through the window's API --------------------------------------
#
# The picker's correctness rests on these: who gets asked, that a switch really
# rebinds the workspace, and that a switch cannot strand a running scan.

@pytest.fixture()
def api(tmp_path, monkeypatch):
    """A JsApi on a throwaway workspace with one extra profile."""
    monkeypatch.setenv("JOBSCOUT_HOME", str(tmp_path / "home"))
    from jobscout import profiles
    from jobscout.config import init_workspace
    init_workspace(profiles.base_root())
    profiles.create("Second")
    return appmod.JsApi()


def test_the_scan_bar_only_ever_moves_forward():
    """Reported: the bar went back and forth. It was drawn from a source's
    position in the list, and parallel boards finish out of order."""
    js = (Path(__file__).resolve().parents[1] / "jobscout" / "web" / "app.js"
          ).read_text(encoding="utf-8")
    assert "source_fetched" in js
    assert "e.index / e.of" not in js, "position is not progress"
    assert "Math.max(SCAN_PROGRESS.width" in js, "the width must never shrink"
    assert "SCAN_PROGRESS.stored += 1" in js


def test_opening_a_card_learns_the_badge_even_when_the_text_is_long(ws, monkeypatch):
    """The reported XING row already had a 3,138-character description, so the
    old "fetch only under 400 characters" rule never looked again and the pill
    could never appear. A posting whose flag is unknown gets one look."""
    from jobscout import api
    from jobscout import db as dbm
    from jobscout.config import load_config
    from jobscout.models import Posting
    from jobscout.score import score_posting
    from jobscout.sources import xing as xmod

    cfg = load_config()
    conn = dbm.connect(cfg.root / "jobscout.db")
    run = dbm.start_run(conn)
    p = Posting(source="xing", title="Fullstack Entwickler", company="X",
                url="https://www.xing.com/jobs/stuttgart-dev-1", external_id="1")
    pid, _, _ = dbm.upsert(conn, p, score_posting(cfg.prefs, p), run, "t")
    dbm.set_description(conn, pid, "Full advert text. " * 200)   # 3,800 chars

    calls = []

    def fake_detail(posting, fetcher):
        calls.append(posting.url)
        posting.early_applicant = True      # the source read the badge
        return None

    monkeypatch.setattr(xmod, "fetch_detail", fake_detail)
    out = api.show_posting(conn, cfg, pid)
    assert calls == ["https://www.xing.com/jobs/stuttgart-dev-1"]
    assert out["early_applicant"] == 1
    row = conn.execute("SELECT early_applicant FROM postings WHERE id=?", (pid,)).fetchone()
    assert row["early_applicant"] == 1


def test_checking_listings_is_its_own_job_not_a_phase_of_the_scan():
    """Scanning reads boards in seconds; checking 1,449 stored rows takes
    minutes. Folding the second into the first would make Scan mean "wait ten
    minutes", so it has its own button, its own thread and the same bar."""
    root = Path(__file__).resolve().parents[1] / "jobscout" / "web"
    js = (root / "app.js").read_text(encoding="utf-8")
    html = (root / "index.html").read_text(encoding="utf-8")
    assert 'id="check-btn"' in html
    for marker in ("checkListings", "pollVerify", "maybeAutoCheck",
                   "verify_start", "boot_verify"):
        assert marker in js, marker
    for name in ("verify_start", "verify_status", "boot_verify", "cancel_verify"):
        assert hasattr(appmod.JsApi, name), name


def test_checking_now_ignores_the_freshness_window(ws, monkeypatch):
    """A scan marks every posting it returns as seen, which is also a liveness
    verdict. Pressing Check listings the same day then found nothing to do, so
    the button has to mean "check them anyway"."""
    from jobscout import verify as vmod
    seen = []

    def fake_pass(cfg, conn, **kw):
        seen.append(kw.get("max_age_days"))
        return {"total": 0, "ok": 0, "dead": 0, "unknown": 0, "batched": 0,
                "cancelled": False, "purged": 0}

    monkeypatch.setattr(vmod, "run_pass", fake_pass)
    api_obj = appmod.JsApi()
    api_obj.verify_start(2, True)
    time.sleep(0.2)
    api_obj.verify_start(2, False)
    time.sleep(0.2)
    assert seen == [0, 3], "the button forces, the boot pass respects freshness"


def test_a_finished_scan_releases_the_check_button():
    """The button was a silent no-op because `POLL` kept its timer id after a
    scan ended and the guard returned before doing anything."""
    js = (Path(__file__).resolve().parents[1] / "jobscout" / "web" / "app.js"
          ).read_text(encoding="utf-8")
    assert "let SCANNING = false;" in js
    assert js.count("POLL = null; SCANNING = false;") >= 3
    assert "if (SCANNING || POLL)" in js
    assert "verify_start(0, true)" in js


def test_the_check_job_reports_what_it_found(ws, monkeypatch):
    from jobscout import verify as vmod

    def fake_pass(cfg, conn, **kw):
        kw["progress"](2, 2, {"ok": 1, "dead": 1, "unknown": 0, "batched": 0})
        return {"total": 2, "ok": 1, "dead": 1, "unknown": 0,
                "batched": 0, "cancelled": False}

    monkeypatch.setattr(vmod, "run_pass", fake_pass)
    api_obj = appmod.JsApi()
    assert api_obj.verify_start()["started"] is True
    deadline = time.time() + 10
    status = api_obj.verify_status()
    while status["running"] and time.time() < deadline:
        time.sleep(0.02)
        status = api_obj.verify_status()
    assert status["running"] is False
    assert status["counts"]["dead"] == 1
    assert status["result"]["total"] == 2


def test_an_early_applicant_posting_gets_a_pill():
    """Only where the board said so: XING's card highlight, LinkedIn's benefit
    line or its advert. A posting that says nothing is unknown, not "no"."""
    web = Path(__file__).resolve().parents[1] / "jobscout" / "web"
    js = (web / "app.js").read_text(encoding="utf-8")
    css = (web / "styles.css").read_text(encoding="utf-8")
    assert "r.early_applicant" in js
    assert "'chip early'" in js
    assert ".chip.early" in css
    assert "--early-bg" in css and "--early-fg" in css


def test_the_window_can_rescore_without_a_scan(ws):
    """Editing a title term changes nothing until something re-runs the scorer,
    and waiting for the next scan is the only other way to get there."""
    import time

    from jobscout import db as dbm
    from jobscout.config import load_config
    from jobscout.models import Posting
    from jobscout.score import score_posting

    cfg = load_config()
    conn = dbm.connect(cfg.root / "jobscout.db")
    run = dbm.start_run(conn)
    for i in range(3):
        p = Posting(source="hn", title=f"Backend Engineer {i}", company="X",
                    url=f"https://x/{i}", external_id=str(i))
        dbm.upsert(conn, p, score_posting(cfg.prefs, p), run, "t")
    conn.close()

    api_obj = appmod.JsApi()
    assert api_obj.rescore_start()["started"] is True
    deadline = time.time() + 20
    status = api_obj.rescore_status()
    while status["running"] and time.time() < deadline:
        time.sleep(0.05)
        status = api_obj.rescore_status()
    assert status["running"] is False
    assert status["error"] is None
    assert status["result"] == {"total": 3, "changed": 0}, \
        "the default profile already scored these; the count is the answer"


def test_launch_asks_when_there_is_a_choice(api):
    out = api.launch()
    assert out["ask"] is True
    assert len(out["profiles"]) == 2


def test_the_app_opens_the_profile_you_used_last(api):
    """Reported: the picker stood in the way at every start. A chosen profile is
    not a question to ask again; the picker is a first-run screen."""
    assert api.switch_profile("Second")["ok"] is True
    fresh = appmod.JsApi()                      # what the next start builds
    out = fresh.launch()
    assert out["ask"] is False
    assert out["active"] == "Second"


def test_choosing_default_is_remembered(tmp_path, monkeypatch):
    """Default has no directory of its own, so it used to leave no trace and the
    app asked again forever. An empty pointer file is the record."""
    monkeypatch.setenv("JOBSCOUT_HOME", str(tmp_path / "home"))
    from jobscout.config import init_workspace
    from jobscout import profiles
    init_workspace(profiles.base_root())
    profiles.create("Second")
    profiles.write_active("")
    assert profiles.has_choice() is True
    out = appmod.JsApi().launch()
    assert out["ask"] is False and out["active"] == ""


def test_launch_asks_only_once_per_run(api):
    """After a switch the page reloads and asks again; it must be told no."""
    assert api.launch()["ask"] is True
    assert api.launch()["ask"] is False


def test_launch_does_not_ask_with_a_single_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBSCOUT_HOME", str(tmp_path / "home"))
    from jobscout.config import init_workspace
    from jobscout import profiles
    init_workspace(profiles.base_root())
    out = appmod.JsApi().launch()
    assert out["ask"] is False, "one profile is not a choice worth a screen"


def test_the_run_that_created_the_workspace_asks_what_to_call_it(
        tmp_path, monkeypatch):
    """The one exception to the rule above: naming your own workspace is the
    first decision a person should get to make, and it is free here."""
    monkeypatch.setenv("JOBSCOUT_HOME", str(tmp_path / "home"))
    from jobscout.config import init_workspace
    from jobscout import profiles
    init_workspace(profiles.base_root())

    fresh = appmod.JsApi()
    fresh._first_run = True                      # what main() sets after init
    assert fresh.launch()["ask"] is True
    assert fresh.launch()["ask"] is False, "still only once per run"


def test_switching_rebinds_config_and_database(api):
    before = api.cfg.root
    out = api.switch_profile("Second")
    assert out["ok"] is True
    assert api.cfg.root != before
    assert api.cfg.root.name == "Second"
    # Ask sqlite which file it actually has open, rather than trusting the
    # config: the point of the switch is that the CONNECTION moved too.
    # Compared as path COMPONENTS, not a string suffix -- a suffix with "/" in
    # it passes on macOS and fails on Windows, which is a broken test rather
    # than a broken switch.
    opened = Path(api.conn.execute("PRAGMA database_list").fetchone()[2])
    assert opened.name == "jobscout.db"
    assert opened.parent.name == "Second"
    assert opened.parent.parent.name == "profiles"


def test_switching_writes_the_choice_to_disk(api):
    from jobscout import profiles
    api.switch_profile("Second")
    assert profiles.read_active() == "Second"


def test_switching_to_something_that_is_not_there_is_refused(api):
    out = api.switch_profile("ghost")
    assert out["ok"] is False
    assert "ghost" in out["error"]


def test_a_switch_is_refused_while_a_scan_is_running(api, monkeypatch):
    """ScanJob keeps its own config and connection, so switching mid-scan would
    have it writing into the profile you just left."""
    class Busy:
        running = True

    monkeypatch.setattr(appmod, "SCAN", Busy())
    out = api.switch_profile("Second")
    assert out["ok"] is False
    assert "scan is running" in out["error"]


def test_creating_from_the_window_makes_and_activates_it(api):
    from jobscout import profiles
    out = api.create_profile("Archaeology")
    assert out["ok"] is True
    assert out["created"] == "Archaeology"
    assert profiles.read_active() == "Archaeology"
    assert api.cfg.root.name == "Archaeology", "and the window follows it"


def test_creating_reports_a_bad_name_instead_of_raising(api):
    out = api.create_profile("../escape")
    assert out["ok"] is False
    assert "letters, numbers" in out["error"]


def test_creating_without_activating_leaves_the_workspace_alone(api):
    from jobscout import profiles
    before = api.cfg.root
    out = api.create_profile("Idle", activate=False)
    assert out["ok"] is True
    assert profiles.read_active() == ""
    assert api.cfg.root == before


# --- the update settings through the window's API ---------------------------
#
# Three separate questions, and conflating them is how the original bug happened:
# may the app ask on its own (`check`), may it install by itself (`auto`), and
# what happens when a person presses the button.

@pytest.fixture()
def upd_api(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBSCOUT_HOME", str(tmp_path / "home"))
    from jobscout import profiles
    from jobscout.config import init_workspace
    init_workspace(profiles.base_root())
    return appmod.JsApi()


def test_the_automatic_check_is_not_made_when_the_setting_is_off(upd_api, monkeypatch):
    upd_api.cfg.raw["updates"] = {"check": False}
    called = []
    monkeypatch.setattr(appmod.updatemod, "check",
                        lambda *a, **k: called.append(1) or {"ok": True})

    out = upd_api.update_check()

    assert out.get("disabled") is True
    assert called == [], "the app must not phone home when told not to"


def test_the_button_checks_even_when_the_setting_is_off(upd_api, monkeypatch):
    """Pressing "Check now" is the instruction; `check: false` is about what the
    app does on its own. Same rule as `jobscout update` in a terminal."""
    upd_api.cfg.raw["updates"] = {"check": False}
    called = []
    monkeypatch.setattr(
        appmod.updatemod, "check",
        lambda *a, **k: called.append(k) or {"ok": True, "update_available": False})

    out = upd_api.update_check(force=True)

    assert len(called) == 1, "the button must ask GitHub"
    assert called[0].get("force") is True, "and it must skip the day-old cache"
    assert out["update_available"] is False


def test_the_window_is_told_whether_to_install_by_itself(upd_api, monkeypatch):
    monkeypatch.setattr(appmod.updatemod, "check",
                        lambda *a, **k: {"ok": True, "update_available": False})
    # the default: the window is told to ASK, not to install
    assert upd_api.update_check(force=True)["auto"] is False

    upd_api.cfg.raw["updates"] = {"auto": True}
    assert upd_api.update_check(force=True)["auto"] is True


def test_app_info_says_which_build_this_is(upd_api):
    """So the window can show the version without a terminal -- and say when it
    is a source checkout, which cannot install an update at all."""
    info = upd_api.app_info()
    assert info["version"] == appmod.updatemod.current_version()
    assert info["frozen"] is False, "a test run is not a packaged build"
    assert info["log"].endswith("update.log")


def test_app_info_never_raises(upd_api, monkeypatch):
    """It is called while the settings pane is opening, so it must not be able
    to break the pane."""
    def boom():
        raise OSError("no idea where I am installed")

    monkeypatch.setattr(appmod.updatemod, "install_root", boom)

    info = upd_api.app_info()

    assert info["version"]
    assert info["frozen"] is False


def test_check_listings_says_where_a_running_check_is():
    """The button used to return in silence while a check ran, and the scan
    failure banner overwrote the check's own progress line, so the control
    looked dead. A second press must report, not vanish."""
    js = (Path(__file__).resolve().parents[1] / "jobscout/web/app.js").read_text(encoding="utf-8")
    body = js.split("async function checkListings(", 1)[1].split("\nasync function ", 1)[0]
    assert "if (VERIFY_POLL) return;" not in body
    assert "verify_status()" in body
    assert "already running" in body


def test_the_check_button_is_never_disabled():
    """A disabled button with no explanation is the bug, not the protection."""
    js = (Path(__file__).resolve().parents[1] / "jobscout/web/app.js").read_text(encoding="utf-8")
    assert "$('check-btn').disabled" not in js
    assert 'aria-busy' in js


def test_a_failed_scan_leaves_its_stack_behind(tmp_path):
    """The window shows one line ("error: unbalanced parenthesis at position
    19"); the log has to say which expression, or the report is a riddle."""
    from jobscout.app import _record_scan_error

    try:
        raise ValueError("boom")
    except ValueError as exc:
        _record_scan_error(tmp_path, exc)
    text = (tmp_path / "scan-error.log").read_text(encoding="utf-8")
    assert "ValueError: boom" in text and "Traceback" in text

    try:
        raise RuntimeError("again")
    except RuntimeError as exc:
        _record_scan_error(tmp_path, exc)
    text = (tmp_path / "scan-error.log").read_text(encoding="utf-8")
    assert "RuntimeError: again" in text and text.count("--- ") == 2


def test_the_grid_is_painted_knowing_the_shortlist():
    """Reported: adverts already in a shortlist showed a + after a restart. The
    first render happened before the list arrived, and nothing repainted it."""
    js = (Path(__file__).resolve().parents[1] / "jobscout" / "web" / "app.js"
          ).read_text(encoding="utf-8")
    boot = js.split("async function boot()", 1)[1].split("\n}", 1)[0]
    assert "await loadShortlists();" in boot
    assert boot.index("await loadShortlists();") < boot.index("    render();")
    assert "syncPickButtons();" in js


def test_the_description_splitter_cuts_sentences_not_words():
    """Reported: "Gehalt ab 70.000 EUR" was cut into "70." and "000 EUR", and
    "Node.js" into "Node." and "js/Express". The pattern allowed a full stop with
    no space after it to end a sentence, and a thousands separator is not one."""
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("node is needed to run the page's own splitter")
    js = (Path(__file__).resolve().parent.parent / "jobscout" / "web" / "app.js"
          ).read_text(encoding="utf-8")
    snippet = js[js.index("const LONG_PARA"):js.index("\nfunction pushParagraph")]
    text = ("Gehalt ab 70.000 EUR jährlich. " * 8 +
            "Node.js/Express Backend, REST APIs. " * 8 +
            "Craft CMS (inkl. Stripe-Integration) und mehr. " * 6)
    script = snippet + "\nconsole.log(JSON.stringify(splitSentences(" + json.dumps(text) + ")));"
    run = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    chunks = json.loads(run.stdout)

    assert chunks
    assert not any(c.startswith(("000", "js/", "Stripe")) for c in chunks), chunks
    assert not any(c.endswith(("70.", "Node.", "inkl.")) for c in chunks), chunks
    assert any("70.000 EUR" in c for c in chunks)
    assert any("Node.js/Express" in c for c in chunks)
