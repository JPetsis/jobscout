"""Nationale Vacaturebank -- DPG's Dutch board, read through the platform API.

The API, the request and the reason for curl_cffi live in ``persgroep``; this
module is the brand. The board is one of the largest in the Netherlands, and
the API returns the full advert text, the employer and the salary band, so one
request carries a hundred postings.
"""
from __future__ import annotations

from ..http import Fetcher
from ..models import Posting
from . import persgroep

NAME = "nationalevacaturebank"
LABEL = "Nationale Vacaturebank"
HOST = "nationalevacaturebank.nl"


def parse(payload: dict) -> list[Posting]:
    return persgroep.parse(payload, NAME, HOST)


def fetch(settings: dict, fetcher: Fetcher) -> list[Posting]:
    return persgroep.fetch(HOST, NAME, settings, fetcher)
