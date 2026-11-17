"""Nationale Vacaturebank and Intermediair: one DPG platform, two brands.

The fixture is a real API response (three adverts, descriptions trimmed) saved
on 2026-11-17. `_get_json` is the only network seam and is replaced in tests, so
nothing here needs curl_cffi or the edge.
"""
import json

from jobscout.sources import REGISTRY, SOURCE_NAMES, intermediair, nationalevacaturebank, persgroep
from jobscout.sources import group_of

NEW_SOURCES = ["nationalevacaturebank", "intermediair"]


class FakeJson:
    def __init__(self, responses):
        self.responses = list(responses)
        self.urls = []
        self.errors = []

    def get(self, url, headers=None, host_delay=None):
        self.urls.append(url)
        return self.responses.pop(0) if self.responses else (404, "")


def test_both_brands_are_registered_and_european():
    for name in NEW_SOURCES:
        assert name in SOURCE_NAMES
        assert REGISTRY[name].NAME == name
        assert group_of(name) == "European Union"
        assert callable(REGISTRY[name].fetch)
        assert callable(REGISTRY[name].parse)


def test_the_api_payload_becomes_postings(fixture_text):
    payload = json.loads(fixture_text("persgroep_jobs.json"))
    ps = nationalevacaturebank.parse(payload)
    assert len(ps) == 3
    p = ps[0]
    assert p.source == "nationalevacaturebank"
    assert p.title == "Wordpress Specialist"
    assert p.company == "Monkey Vision"
    assert p.location == "Nijmegen"
    assert p.url.startswith("https://www.nationalevacaturebank.nl/vacature/")
    assert p.external_id == "db6a8153-783d-4f53-9fe2-0f01e748f5d6"
    assert p.posted_at == "2026-11-15"
    assert p.expires_at == "2027-01-14"
    assert "<p>" not in p.description and "Werken bij Monkey Vision" in p.description


def test_a_salary_band_is_read_from_the_payload(fixture_text):
    payload = json.loads(fixture_text("persgroep_jobs.json"))
    p = nationalevacaturebank.parse(payload)[2]
    assert p.title == "Lead PHP Developer Hoger Onderwijs"
    assert (p.salary_min, p.salary_max) == (6000, 6000)
    assert p.salary_period == "month"
    assert p.salary_currency == "EUR"


def test_the_brand_is_the_path_segment(monkeypatch, fixture_text):
    payload = json.loads(fixture_text("persgroep_jobs.json"))
    seen = []

    def fake(url, referer, session=None):
        seen.append((url, referer))
        return payload

    monkeypatch.setattr(persgroep, "_get_json", fake)
    monkeypatch.setattr(persgroep, "_session", lambda: None)
    monkeypatch.setattr(persgroep.time, "sleep", lambda _s: None)

    intermediair.fetch({"queries": [{"keywords": "php developer"}]}, FakeJson([]))
    assert seen[0][0].startswith(
        "https://api.intermediair.nl/api/jobs/v3/sites/intermediair.nl/jobs?")
    assert "query=php+developer" in seen[0][0]
    assert "limit=100" in seen[0][0] and "sort=date" in seen[0][0]
    assert seen[0][1] == "https://www.intermediair.nl/"

    seen.clear()
    nationalevacaturebank.fetch({"queries": [{"keywords": "php"}]}, FakeJson([]))
    assert seen[0][0].startswith(
        "https://api.nationalevacaturebank.nl/api/jobs/v3/sites/"
        "nationalevacaturebank.nl/jobs?")


def test_a_failed_page_is_reported_not_raised(monkeypatch):
    def boom(url, referer, session=None):
        raise RuntimeError("HTTP 403")

    monkeypatch.setattr(persgroep, "_get_json", boom)
    monkeypatch.setattr(persgroep, "_session", lambda: None)
    fetcher = FakeJson([])
    rows = nationalevacaturebank.fetch({"queries": [{"keywords": "php"}]}, fetcher)
    assert rows == []
    assert any("HTTP 403" in e for e in fetcher.errors)


def test_paging_follows_the_payload(monkeypatch, fixture_text):
    payload = json.loads(fixture_text("persgroep_jobs.json"))
    payload["pages"] = 2
    urls = []

    def fake(url, referer, session=None):
        urls.append(url)
        return payload

    monkeypatch.setattr(persgroep, "_get_json", fake)
    monkeypatch.setattr(persgroep, "_session", lambda: None)
    monkeypatch.setattr(persgroep.time, "sleep", lambda _s: None)

    rows = nationalevacaturebank.fetch({"queries": [{"keywords": "php", "pages": 2}]},
                                       FakeJson([]))
    assert len(urls) == 2 and "page=2" in urls[1]
    assert len(rows) == 6


def test_a_payload_without_a_title_is_skipped():
    payload = {"_embedded": {"jobs": [{"id": "x", "title": ""},
                                      {"id": "y", "title": "PHP Developer"}]}}
    rows = nationalevacaturebank.parse(payload)
    assert [p.title for p in rows] == ["PHP Developer"]
