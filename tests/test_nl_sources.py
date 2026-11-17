"""The Dutch sources: StepStone NL, AcademicTransfer and YoungCapital.

Fixtures are three real cards each, cut from the live pages on 2026-11-17.
Relative dates are asserted through `nl_rel_date` with an explicit "today"
because the cards say "5 dagen geleden"; the parser test only checks the shape.
"""
import datetime as _dt

from jobscout.models import Posting
from jobscout.sources import (REGISTRY, SOURCE_NAMES, academictransfer,
                              stepstone_nl, youngcapital)
from jobscout.sources import group_of, is_direct
from jobscout.textutil import nl_rel_date

NEW_SOURCES = ["stepstone_nl", "youngcapital", "academictransfer"]


class FakeGet:
    def __init__(self, responses):
        self.responses = list(responses)
        self.urls = []
        self.errors = []

    def get(self, url, headers=None, host_delay=None):
        self.urls.append(url)
        return self.responses.pop(0) if self.responses else (404, "")


def test_the_batch_is_registered_and_grouped():
    for name in NEW_SOURCES:
        assert name in SOURCE_NAMES
        assert REGISTRY[name].NAME == name
        assert callable(REGISTRY[name].fetch)
        assert callable(REGISTRY[name].parse)
        # none of the three is the employer's own page
        assert is_direct(name) is False
    assert group_of("stepstone_nl") == group_of("youngcapital") == "European Union"
    assert group_of("academictransfer") == "Academic & research"


# --- the date words -------------------------------------------------------

def test_dutch_relative_dates():
    today = _dt.date(2026, 11, 17)
    assert nl_rel_date("vandaag", today=today) == "2026-11-17"
    assert nl_rel_date("gisteren", today=today) == "2026-11-16"
    assert nl_rel_date("5 dagen geleden", today=today) == "2026-11-12"
    assert nl_rel_date("1 week geleden", today=today) == "2026-11-10"
    assert nl_rel_date("2 weken geleden", today=today) == "2026-11-03"
    assert nl_rel_date("een maand geleden", today=today) == "2026-10-18"
    assert nl_rel_date("3 uur geleden", today=today) == "2026-11-17"
    assert nl_rel_date("", today=today) == ""
    assert nl_rel_date("onbekend", today=today) == ""


# --- StepStone NL ---------------------------------------------------------

def test_stepstone_nl_cards(fixture_text):
    ps = stepstone_nl.parse(fixture_text("stepstone_nl.html"))
    assert len(ps) == 3
    p = ps[0]
    assert p.source == "stepstone_nl"
    assert p.title == ("Front End Sales Manager Transportation Heavy & Light "
                       "Industry Benelux (m/w/d)")
    assert p.company == "Kelvion Holding GmbH"
    assert p.location == "Doetinchem"
    assert p.url.startswith("https://www.stepstone.nl/banen--")
    assert p.external_id.isdigit()
    assert len(p.posted_at) == 10 and p.posted_at[4] == "-"


def test_stepstone_nl_fetches_the_dutch_path(fixture_text):
    body = fixture_text("stepstone_nl.html")
    fake = FakeGet([(200, body), (200, body)])
    stepstone_nl.fetch({"queries": [{"keywords": "software ontwikkelaar", "pages": 2}]}, fake)
    assert fake.urls == [
        "https://www.stepstone.nl/vacatures/software-ontwikkelaar?page=1",
        "https://www.stepstone.nl/vacatures/software-ontwikkelaar?page=2",
    ]


def test_stepstone_nl_reports_a_bad_status_and_keeps_going():
    fake = FakeGet([(503, ""), (200, "<html></html>")])
    stepstone_nl.fetch({"queries": [{"keywords": "php", "pages": 1},
                                    {"keywords": "symfony", "pages": 1}]}, fake)
    assert any("503" in e for e in fake.errors)
    assert len(fake.urls) == 2


# --- AcademicTransfer -----------------------------------------------------

def test_academictransfer_cards(fixture_text):
    ps = academictransfer.parse(fixture_text("academictransfer.html"))
    assert len(ps) == 3
    p = ps[0]
    assert p.source == "academictransfer"
    assert p.title == ("Assistant, Associate, or Full Professor In Process "
                       "Systems Engineering")
    assert p.company == "Eindhoven University of Technology (TU/e)"
    assert p.location == "Eindhoven"
    assert p.external_id == "365143"
    assert p.posted_at == "2026-10-29"
    assert p.expires_at == "2026-12-09"
    assert p.description.startswith("The Department of Chemical Engineering")


def test_academictransfer_a_card_without_a_city_is_still_dutch(fixture_text):
    card = fixture_text("academictransfer.html")
    card = card.replace("</svg> Eindhoven</span>", "</svg></span>")
    ps = academictransfer.parse(card)
    assert ps and ps[0].location == "Netherlands"


def test_academictransfer_detail_reads_the_nuxt_payload():
    """The page's JSON-LD has no description; the advert sits in the Nuxt
    payload as an escaped HTML string, and the generic extractor would settle
    for the 260-character social blurb."""
    body = (
        '<html><head><meta property="og:description" content="Short blurb.">'
        '</head><body><script>window.__NUXT__={"data":[{"title":"x",'
        '"description":"\\u003Cstrong>Postdoctoral Researcher\\u003C/strong>'
        '\\u003Cbr>The Department of World Archaeology is looking for a '
        'researcher.\\u003Cul>\\u003Cli>Fieldwork in Leiden\\u003C/li>'
        '\\u003C/ul>"}]}</script></body></html>')
    fake = FakeGet([(200, body)])
    p = Posting(source="academictransfer", title="x",
                url="https://www.academictransfer.com/en/jobs/1/x/")
    text = academictransfer.fetch_detail(p, fake)
    assert "The Department of World Archaeology" in text
    assert "Short blurb" not in text
    assert "\n• Fieldwork in Leiden" in text


def test_academictransfer_fetches_the_query():
    fake = FakeGet([(200, "<html></html>")])
    academictransfer.fetch({"queries": [{"keywords": "archaeology"}]}, fake)
    assert fake.urls == ["https://www.academictransfer.com/en/jobs/?q=archaeology"]


# --- YoungCapital ---------------------------------------------------------

def test_youngcapital_cards(fixture_text):
    ps = youngcapital.parse(fixture_text("youngcapital.html"))
    assert len(ps) == 3
    p = ps[0]
    assert p.source == "youngcapital"
    assert p.title == "Fulltime Loodsmedewerker in Drachten"
    assert p.external_id == "6726144"
    assert p.location == "Drachten"
    assert p.url.endswith("/vacatures/6726144-fulltime-loodsmedewerker-in-drachten")
    assert (p.salary_min, p.salary_max) == (14.99, 19.01)
    assert p.salary_period == "hour"
    assert p.salary_currency == "EUR"
    assert p.compensation == "Tussen €14,99 en €19,01 per uur"


def test_youngcapital_reads_the_early_applicant_note():
    card = ('<a data-job-opening-id="1" data-job-opening-title="PHP developer" '
            'href="/vacatures/1-php-developer"><h3>PHP developer</h3>'
            '<div class="extra-chance-label">Nieuw! Solliciteer als één van de '
            'eersten</div></a>')
    assert youngcapital.parse(card)[0].early_applicant is True


def test_youngcapital_fetches_search_and_page(fixture_text):
    fake = FakeGet([(200, fixture_text("youngcapital.html")),
                    (200, fixture_text("youngcapital.html"))])
    youngcapital.fetch({"queries": [{"keywords": "php developer", "pages": 2}]}, fake)
    assert fake.urls[0].startswith("https://www.youngcapital.nl/vacatures?")
    assert "search%5Bkeywords_scope%5D=php+developer" in fake.urls[0]
    assert fake.urls[1].endswith("page=2")


def test_youngcapital_stops_on_a_failed_page():
    fake = FakeGet([(403, "")])
    youngcapital.fetch({"queries": [{"keywords": "php", "pages": 3}]}, fake)
    assert len(fake.urls) == 1
    assert any("403" in e for e in fake.errors)


def test_a_card_without_a_title_is_dropped():
    """A title is the matcher's only anchor; markup must never stand in for it."""
    card = ('<a data-job-opening-id="9" href="/vacatures/9-x">'
            '<p>no heading here</p></a>')
    assert youngcapital.parse(card) == []
