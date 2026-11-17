"""Intermediair -- DPG's career platform for professionals, same API as NVB.

Thin brand adapter over ``persgroep``. The pool is smaller and skews senior /
consultancy (a PHP search returns a handful of adverts), which is worth knowing
before reading a low count as a broken parser.
"""
from __future__ import annotations

from ..http import Fetcher
from ..models import Posting
from . import persgroep

NAME = "intermediair"
LABEL = "Intermediair"
HOST = "intermediair.nl"


def parse(payload: dict) -> list[Posting]:
    return persgroep.parse(payload, NAME, HOST)


def fetch(settings: dict, fetcher: Fetcher) -> list[Posting]:
    return persgroep.fetch(HOST, NAME, settings, fetcher)
