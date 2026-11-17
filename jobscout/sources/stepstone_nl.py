"""StepStone NL — the Dutch StepStone, same card markup as the German board.

One platform, one parser: ``stepstone.nl`` renders the identical
``data-testid="job-item"`` cards and ``-inline.html`` ids, only the host, the
path (``/banen--`` instead of ``/stellenangebote--``) and the date language
differ, so this module supplies those three things and reuses
``stepstone.parse_cards``. The detail pages are the same platform too and go
through the shared JSON-LD extractor.

Search is a plain GET (``/vacatures/<keywords>?page=N``), no token, no browser.
"""
from __future__ import annotations

import re

from ..http import Fetcher
from ..models import Posting
from ..textutil import nl_rel_date, slug
from . import stepstone

NAME = "stepstone_nl"
LABEL = "StepStone NL"
BASE = "https://www.stepstone.nl"

# The link is absolute on this board ("https://www.stepstone.nl/banen--...").
_RE_HREF = re.compile(
    r'href="(?:(?:https?://(?:www\.)?stepstone\.nl)?(/banen--[^"]+))"')


def parse(text: str) -> list[Posting]:
    return stepstone.parse_cards(text, BASE, _RE_HREF, nl_rel_date, NAME)


def fetch(settings: dict, fetcher: Fetcher) -> list[Posting]:
    out: list[Posting] = []
    for q in settings.get("queries", []):
        if not isinstance(q, dict):
            continue
        kw = slug(str(q.get("keywords", "")))
        if not kw:
            continue
        base = f"{BASE}/vacatures/{kw}"
        for page in range(1, int(q.get("pages", 1)) + 1):
            try:
                status, text = fetcher.get(f"{base}?page={page}", host_delay=1.2)
            except Exception as e:  # a dead page must not kill the other queries
                fetcher.errors.append(f"stepstone_nl/{kw}: {e}")
                break
            if status != 200:
                fetcher.errors.append(
                    f"stepstone_nl/{kw}: HTTP {status} page {page}")
                break
            page_items = parse(text)
            out.extend(page_items)
            if not page_items:
                break
    return out


def fetch_detail(p: Posting, fetcher: Fetcher) -> str | None:
    from .. import detail as detailmod
    return detailmod.html_detail(p.url, fetcher)
