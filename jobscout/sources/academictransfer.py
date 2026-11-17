"""AcademicTransfer — the Dutch academic job board, server-rendered results.

The public search (``/en/jobs/?q=<keywords>``) returns ten cards per query in
the initial HTML, each with the published date and the employer-declared
deadline as ISO timestamps in ``<time datetime>``. The board's own "load more"
button talks to ``api.academictransfer.com`` with a session the anonymous page
does not carry (a plain GET answers 401), so this module reads exactly the ten
the server sent and does not pretend to page. Several query variants are the
way to see more.

Every posting here is in the Netherlands, so a card without a location line is
still Dutch and gets "Netherlands" rather than being dropped.
"""
from __future__ import annotations

import json
import re
import urllib.parse

from ..http import Fetcher
from ..models import Posting
from ..textutil import clean_html, clean_html_lines, slug, strip_null_runs

NAME = "academictransfer"
LABEL = "AcademicTransfer"
BASE = "https://www.academictransfer.com"
SEARCH = BASE + "/en/jobs/"

_CARD = re.compile(r"<article[^>]*>(.*?)</article>", re.S)
_LINK = re.compile(r'<a href="(/en/jobs/(\d+)/[^"]*)"')
_TITLE = re.compile(r"<h3[^>]*>(.*?)</h3>", re.S)
_SNIPPET = re.compile(r'<p class="text-at-body[^"]*">(.*?)</p>', re.S)
_COMPANY = re.compile(r'<span class="text-at-small text-gray-700[^"]*">(.*?)</span>', re.S)
_COMPANY_ALT = re.compile(r'<img[^>]*\balt="([^"]{2,120})"')
_LOC = re.compile(
    r'<span class="text-at-small flex items-center gap-1 text-gray-500">'
    r".*?</svg>\s*([^<]+)</span>", re.S)
_PUBLISHED = re.compile(r"Published\s*<time[^>]*datetime=\"([^\"]+)\"", re.S)
_DEADLINE = re.compile(r"Deadline\s*<time[^>]*datetime=\"([^\"]+)\"", re.S)
# The detail page is a Nuxt app: the whole advert sits in its server payload as
# an escaped HTML string, and the JSON-LD on the page carries no description at
# all, so the generic extractor falls back to a 260-character social blurb.
_DESC_FIELD = re.compile(r'"description":"((?:[^"\\]|\\.)*)"')


def _text(markup: str) -> str:
    return clean_html(markup).strip()


def _date(m) -> str:
    """ISO timestamp from a <time datetime>: only the date part is stored."""
    return m.group(1)[:10] if m else ""


def parse(text: str) -> list[Posting]:
    out, seen = [], set()
    for chunk in _CARD.findall(text):
        link = _LINK.search(chunk)
        title = _TITLE.search(chunk)
        if not link or not title:
            continue
        url = BASE + link.group(1)
        if url in seen:
            continue
        seen.add(url)
        company = _COMPANY.search(chunk) or _COMPANY_ALT.search(chunk)
        loc = _LOC.search(chunk)
        snippet = _SNIPPET.search(chunk)
        out.append(Posting(
            source=NAME,
            title=_text(title.group(1)),
            company=_text(company.group(1)) if company else "",
            location=_text(loc.group(1)) if loc else "Netherlands",
            url=url,
            external_id=link.group(2),
            posted_at=_date(_PUBLISHED.search(chunk)),
            expires_at=_date(_DEADLINE.search(chunk)),
            description=_text(snippet.group(1)) if snippet else "",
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
        url = SEARCH + "?" + urllib.parse.urlencode({"q": kw})
        try:
            status, text = fetcher.get(url, host_delay=1.2)
        except Exception as e:
            fetcher.errors.append(f"academictransfer/{slug(kw)}: {e}")
            continue
        if status != 200:
            fetcher.errors.append(f"academictransfer/{slug(kw)}: HTTP {status}")
            continue
        out.extend(parse(text))
    return out


def _payload_description(html: str) -> str:
    """The advert text from the Nuxt payload, as paragraphs and bullets."""
    best = ""
    for raw in _DESC_FIELD.findall(html or ""):
        try:
            value = json.loads(f'"{raw}"')
        except ValueError:
            continue
        text = strip_null_runs(clean_html_lines(value))
        if len(text) > len(best):
            best = text
    return best


def fetch_detail(p: Posting, fetcher: Fetcher) -> str | None:
    from .. import detail as detailmod
    desc, _why, raw = detailmod.html_detail_page(p.url, fetcher)
    full = _payload_description(raw)
    return full if len(full) > len(desc or "") else (desc or None)
