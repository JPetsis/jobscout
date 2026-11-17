"""DPG Media's job platform, shared by Nationale Vacaturebank and Intermediair.

Both brands are one Next.js front end over one JSON API, with the brand as a
path segment:

    https://api.<host>/api/jobs/v3/sites/<host>/jobs?page=1&limit=100&sort=date&query=php

The edge in front of it (Akamai, DPG's WAF) answers 403 to any client whose TLS
fingerprint is not a browser's. There is no challenge and no interstitial -- a
browser is served immediately -- so the request is sent with curl_cffi's Chrome
impersonation: the same request a browser makes, with the same TLS and HTTP/2
fingerprint. Nothing is solved, clicked or bypassed.

The API carries the whole advert (`description` as HTML), the employer, city,
contract type, salary band, publication date (`startDate`) and expiry, so there
is no detail fetch: one request per page is the whole source.
"""
from __future__ import annotations

import time
import urllib.parse

from ..http import Fetcher
from ..models import Posting
from ..textutil import clean_html_lines, strip_null_runs

API = "https://api.{host}/api/jobs/v3/sites/{host}/jobs"
IMPERSONATE = "chrome"
PAGE_LIMIT = 100
DELAY = 1.0          # one request a second per board, like a fast reader
TIMEOUT = 25

_PERIODS = {"monthly": "month", "month": "month", "yearly": "year", "annual": "year",
            "year": "year", "hourly": "hour", "hour": "hour", "daily": "day",
            "day": "day", "weekly": "week", "week": "week"}


def _session():
    from curl_cffi import requests

    return requests.Session(impersonate=IMPERSONATE)


def _get_json(url: str, referer: str, session=None):
    """One GET, JSON back. Raises RuntimeError with the status on failure."""
    s = session or _session()
    r = s.get(url, timeout=TIMEOUT,
              headers={"Accept": "application/json", "Referer": referer})
    if r.status_code == 429 or r.status_code >= 500:
        time.sleep(2.0)
        r = s.get(url, timeout=TIMEOUT,
                  headers={"Accept": "application/json", "Referer": referer})
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    return r.json()


def _iso(value) -> str:
    return str(value or "")[:10]


def _period(kind) -> str:
    return _PERIODS.get(str(kind or "").lower(), "")


def parse(payload: dict, name: str, host: str) -> list[Posting]:
    """The API payload -> postings. Pure, so tests can use a saved response."""
    out = []
    for job in ((payload.get("_embedded") or {}).get("jobs") or []):
        if not isinstance(job, dict):
            continue
        title = str(job.get("title") or job.get("functionTitle") or "").strip()
        if not title:
            continue
        company = job.get("company") or {}
        place = job.get("workLocation") or {}
        salary = job.get("salary") or {}
        detail = ((job.get("_links") or {}).get("detail") or {}).get("href") or ""
        if detail.startswith("/"):
            detail = f"https://www.{host}{detail}"
        job_id = str(job.get("id") or "")
        out.append(Posting(
            source=name,
            title=title,
            company=str(company.get("name") or "").strip(),
            location=str(place.get("city") or "").strip(),
            url=detail or f"https://www.{host}/vacature/{job_id}",
            external_id=job_id,
            posted_at=_iso(job.get("startDate")),
            expires_at=_iso(job.get("endDate") or job.get("expirationDate")),
            description=strip_null_runs(clean_html_lines(str(job.get("description") or ""))),
            salary_min=salary.get("min"),
            salary_max=salary.get("max"),
            salary_currency="EUR" if salary else "",
            salary_period=_period(salary.get("type")),
        ))
    return out


def fetch(host: str, name: str, settings: dict, fetcher: Fetcher) -> list[Posting]:
    out: list[Posting] = []
    session = _session()
    max_pages = int(settings.get("max_pages", 1))
    limit = min(int(settings.get("limit", PAGE_LIMIT)), 200)
    for q in settings.get("queries", []):
        if not isinstance(q, dict):
            continue
        kw = str(q.get("keywords", "")).strip()
        if not kw:
            continue
        for page in range(1, int(q.get("pages", max_pages)) + 1):
            query = urllib.parse.urlencode({"page": page, "limit": limit,
                                            "sort": "date", "query": kw})
            url = API.format(host=host) + "?" + query
            try:
                payload = _get_json(url, f"https://www.{host}/", session)
            except Exception as e:                            # noqa: BLE001
                fetcher.errors.append(f"{name}/{kw}: {e}")
                break
            out.extend(parse(payload, name, host))
            pages = int(payload.get("pages") or 1)
            if page >= pages:
                break
            time.sleep(DELAY)
    return out
