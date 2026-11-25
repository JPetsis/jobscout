"""The EURES liveness verdict must not call a live advert withdrawn.

Reported from the archaeology profile: a Senckenberg advert with a 7 January
deadline disappeared after "Check listings". The check searched the whole
117-character title, the EURES search treated it as a bag of words and answered
fifty unrelated jobs (Norwegian sales roles), the advert's id was not among
them, and the row was marked dead and purged. Searching "Paläogenomik" finds
the same advert immediately.
"""
from __future__ import annotations

import datetime as _dt

from jobscout.verify import _eures_terms, _eures_verdict

TITLE = ("Wissenschaftliche*n Mitarbeiter*in (m/w/d) für Archäo- und "
         "Paläogenomik (Tenure Track) (Archäologe/Archäologin)")
OTHER = {"id": "other-1", "title": "Ledende fagutvikler i indremedisin"}


class FakePost:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = 0
        self.errors: list[str] = []

    def post_json(self, url, payload):
        self.calls += 1
        return self.answers.pop(0) if self.answers else {"jvs": []}


def _row(**kw):
    today = _dt.date.today().isoformat()
    base = {"title": TITLE, "expires_at": "", "posted_at": today,
            "external_id": "MJAzOTEtMDA2ODg3Nzk3MC1TIDE"}
    base.update(kw)
    return base


def test_the_title_is_reduced_to_a_few_long_words():
    terms = _eures_terms(TITLE)
    assert "Paläogenomik" in terms
    assert "Archäologin" in terms or "Archäologe" in terms
    assert len(terms) <= 4
    assert all(len(t) >= 8 and "*" not in t for t in terms)


def test_a_broad_word_first_does_not_stop_the_search():
    """"Wissenschaftliche" is longer than "Paläogenomik" and matches everything;
    the run must keep trying the next word instead of giving up."""
    unrelated = [dict(OTHER, id=f"x{i}") for i in range(50)]
    hits = [{"id": "MJAzOTEtMDA2ODg3Nzk3MC1TIDE", "title": TITLE}]
    fake = FakePost([{"jvs": unrelated}, {"jvs": hits}])
    assert _eures_verdict(fake, _row()) == ("ok", "")
    assert fake.calls == 2


def test_a_capped_answer_proves_nothing():
    """Fifty unrelated hits is the search being broad, not the advert being gone."""
    unrelated = [dict(OTHER, id=f"x{i}") for i in range(50)]
    fake = FakePost([{"jvs": unrelated}] * 3)
    state, note = _eures_verdict(fake, _row())
    assert state == "unknown"
    assert "too broad" in note


def test_a_focused_answer_without_the_advert_is_dead():
    fake = FakePost([{"jvs": [OTHER, dict(OTHER, id="other-2")]}])
    state, note = _eures_verdict(fake, _row())
    assert state == "dead"
    assert "not among" in note


def test_the_advert_found_is_alive_even_in_a_full_page():
    hits = [dict(OTHER, id=f"x{i}") for i in range(49)]
    hits.append({"id": "MJAzOTEtMDA2ODg3Nzk3MC1TIDE", "title": TITLE})
    fake = FakePost([{"jvs": hits}])
    assert _eures_verdict(fake, _row()) == ("ok", "")


def test_an_empty_answer_for_every_word_is_not_a_verdict():
    """A zero-hit search may be a tokeniser quirk; never delete a row on it."""
    fake = FakePost([{"jvs": []}] * 4)
    state, note = _eures_verdict(fake, _row())
    assert state == "unknown"
    assert fake.calls == len(_eures_terms(TITLE))


def test_a_short_title_is_not_searched():
    fake = FakePost([])
    state, note = _eures_verdict(fake, _row(title="Curator"))
    assert state == "unknown" and "too short" in note
    assert fake.calls == 0


def test_an_old_posting_outside_the_search_window_is_not_searched():
    fake = FakePost([])
    old = (_dt.date.today() - _dt.timedelta(days=40)).isoformat()
    state, note = _eures_verdict(fake, _row(posted_at=old))
    assert state == "unknown" and "search window" in note
    assert fake.calls == 0
