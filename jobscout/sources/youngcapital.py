"""YoungCapital — a Dutch staffing agency's own board, server-rendered.

The search (``/vacatures?search=<keywords>&page=N``) returns 30 cards in the
initial HTML and every fact sits in attributes on the card's anchor:
``data-job-opening-id``, ``-title``, ``-salary-min``, ``-salary-max``, plus the
location and hours as icon rows. No token, no browser.

The agency does not print its client's name on the card, so ``company`` stays
empty rather than being filled with "YoungCapital": the app shows the agency as
the advertiser, and a made-up employer would be worse than a missing one. The
detail page is read on demand for the text.
"""
from __future__ import annotations

import re
import urllib.parse

from ..http import Fetcher
from ..models import Posting
from ..textutil import clean_html, slug

NAME = "youngcapital"
LABEL = "YoungCapital"
BASE = "https://www.youngcapital.nl"
SEARCH = BASE + "/vacatures"

_CARD = re.compile(
    r'(<a\b[^>]*\bdata-job-opening-id="(\d+)"[^>]*>)(.*?)</a>', re.S)
_ATTR = re.compile(r'data-job-opening-([a-z-]+)="([^"]*)"')
_HREF = re.compile(r'href="(/vacatures/[^"]+)"')
_LOCATION = re.compile(
    r'nyc-icon-location[^>]*>\s*</span>\s*<span>([^<]+)</span>', re.S)
_SALARY = re.compile(
    r'nyc-icon-euro-circle[^>]*>\s*</span>\s*<span>([^<]+)</span>', re.S)
# "Nieuw! Solliciteer als één van de eersten" -- accented, and the wording
# varies, so match the part that does not.
_EARLY = re.compile(r"van de eersten|one of the first", re.I)
_H3 = re.compile(r"<h3[^>]*>(.*?)</h3>", re.S)


def _attr(tag: str, name: str) -> str:
    return dict(_ATTR.findall(tag)).get(name, "").strip()


def _text(markup: str) -> str:
    return clean_html(markup).strip()


def _money(value: str) -> float | None:
    try:
        return float(value.replace(",", "."))
    except (TypeError, ValueError):
        return None


def parse(text: str) -> list[Posting]:
    out, seen = [], set()
    for tag, job_id, chunk in _CARD.findall(text):
        # The anchor's attribute is the title; the <h3> is the same text and a
        # fallback. Nothing else may become a title: a card cut by a lazy regex
        # would otherwise store its own markup as the role name.
        title = _attr(tag, "title")
        if not title:
            h3 = _H3.search(chunk)
            title = _text(h3.group(1)) if h3 else ""
        if not title:
            continue
        href = _HREF.search(tag) or _HREF.search(chunk)
        if not href:
            continue
        url = BASE + href.group(1)
        if url in seen:
            continue
        seen.add(url)
        loc = _LOCATION.search(chunk)
        salary = _SALARY.search(chunk)
        low, high = _money(_attr(tag, "salary-min")), _money(_attr(tag, "salary-max"))
        out.append(Posting(
            source=NAME,
            title=title,
            location=clean_html(loc.group(1)).strip() if loc else "",
            url=url,
            external_id=job_id,
            description="",
            compensation=clean_html(salary.group(1)).strip() if salary else "",
            salary_min=low,
            salary_max=high,
            salary_currency="EUR" if (low or high) else "",
            salary_period="hour" if (low or high) else "",
            early_applicant=bool(_EARLY.search(chunk)),
        ))
    return out


def fetch(settings: dict, fetcher: Fetcher) -> list[Posting]:
    out: list[Posting] = []
    for q in settings.get("queries", []):
        if not isinstance(q, dict):
            continue
        kw = str(q.get("keywords", "")).strip()
        if not kw:
            continue
        for page in range(1, int(q.get("pages", 1)) + 1):
            # The board is a Rails app: the keyword field is
            # `search[keywords_scope]`, and a plain `search=` is ignored (the
            # page answers 200 with the newest vacancies of every kind, which
            # fills the store with delivery jobs).
            url = SEARCH + "?" + urllib.parse.urlencode(
                {"search[keywords_scope]": kw, "page": page})
            try:
                status, text = fetcher.get(url, host_delay=1.2)
            except Exception as e:
                fetcher.errors.append(f"youngcapital/{slug(kw)}: {e}")
                break
            if status != 200:
                fetcher.errors.append(
                    f"youngcapital/{slug(kw)}: HTTP {status} page {page}")
                break
            page_items = parse(text)
            out.extend(page_items)
            if not page_items:
                break
    return out


def fetch_detail(p: Posting, fetcher: Fetcher) -> str | None:
    from .. import detail as detailmod
    return detailmod.html_detail(p.url, fetcher)
