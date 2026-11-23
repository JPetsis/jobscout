"""GermanTechJobs — RSS feed of German IT roles (germantechjobs.de/rss).

One request returns the board (830 items live on 2026-10-15). Every title is
"Role @ Company [salary]" and the description repeats the salary plus
requirements. Item links carry tracking (`?utm_source=our_rss_feed`) which is
stripped so the stored URL is the canonical job page. The feed carries no
location field, but republished items put the city in the title
("Role - City @ Company"); a tail that is provably a place becomes `location`,
and the rest of the title is left clean so dedupe can work.

SwissDevJobs runs the same platform: swissdevjobs.py imports this module's
parser and feed helper rather than re-implementing them.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from .. import geo
from ..http import Fetcher
from ..models import Posting
from ..textutil import clean_html_lines

NAME = "germantechjobs"
LABEL = "GermanTechJobs"
FEED = "https://germantechjobs.de/rss"

_DESC = "{http://purl.org/rss/1.0/modules/content/}encoded"
_SALARY = re.compile(r"\s*\[([^\]]+)\]\s*$")


def clean_title(base: str, company: str) -> tuple[str, str]:
    """Split a feed title into the role and the place it decorates it with.

    The feed republishes adverts whose title already carries the employer and
    the city: "Backend-Developer (m/w/d) Cloud & Fullstack - TOUGH Training GmbH
    - Würzburg @ TOUGH Training GmbH". Keeping that tail as part of the title is
    how one advert became three rows: the same job arrived as "... - Würzburg",
    "... - TOUGH Training GmbH - Würzburg" and "... - Würzburg oder Essen -
    Würzburg", and a title that differs everywhere cannot be deduped.

    Only a tail that is provably a place is removed -- every part a known city,
    a country or "remote". " - Spring Boot" stays, even though "spring" is a town
    somewhere.
    """
    title = (base or "").strip()
    places: list[str] = []
    # The employer and the city can arrive in either order and repeat
    # ("Role - Company - City - City"), so alternate until neither applies.
    for _ in range(3):
        changed = False
        if company:
            suffix = " - " + company
            if title.lower().endswith(suffix.lower()):
                title = title[:-len(suffix)].strip()
                changed = True
        head, sep, tail = title.rpartition(" - ")
        if sep and len(head) >= 8 and geo.is_known_place(tail.strip()):
            places.append(tail.strip())
            title = head.strip()
            changed = True
        if not changed:
            break
    if not places:
        return title, ""
    # The most specific tail wins ("Würzburg oder Essen" over "Würzburg"), and
    # its alternatives become a comma list so both this board's copies and the
    # other boards' ("Essen, Würzburg") read as the same set of places.
    best = max(places, key=len)
    parts = [x.strip() for x in re.split(r"\s+oder\s+", best) if x.strip()]
    return title, ", ".join(parts)


def _rfc822(s: str) -> str:
    try:
        return parsedate_to_datetime(s).date().isoformat()
    except (TypeError, ValueError, OverflowError):
        return ""


def parse_items(text: str, source: str) -> list[Posting]:
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return []
    out = []
    for item in root.iter("item"):
        raw_title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip().split("?", 1)[0]
        if not raw_title or not link:
            continue
        m = _SALARY.search(raw_title)
        comp = m.group(1).strip() if m else ""
        base = (_SALARY.sub("", raw_title) if m else raw_title).strip()
        title, company = base, ""
        if " @ " in base:
            title, company = [p.strip() for p in base.rsplit(" @ ", 1)]
        title, location = clean_title(title, company)
        desc = ""
        for tag in (_DESC, "description"):
            el = item.find(tag)
            if el is not None and el.text:
                desc = clean_html_lines(el.text)
                break
        out.append(Posting(
            source=source,
            title=title,
            company=company,
            location=location,
            url=link,
            external_id=link,
            posted_at=_rfc822((item.findtext("pubDate") or "").strip()),
            description=desc[:6000],
            compensation=comp,
        ))
    return out


def fetch_feed(fetcher: Fetcher, url: str, source: str) -> list[Posting]:
    try:
        status, text = fetcher.get(url)
    except Exception as e:                                      # noqa: BLE001
        fetcher.errors.append(f"{source}: {e}")
        return []
    if status != 200:
        fetcher.errors.append(f"{source}: HTTP {status}")
        return []
    return parse_items(text, source)


def parse(text: str) -> list[Posting]:
    return parse_items(text, NAME)


def fetch(settings: dict, fetcher: Fetcher) -> list[Posting]:
    return fetch_feed(fetcher, FEED, NAME)
