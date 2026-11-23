"""Polite HTTP client: browser UA, per-host pacing, retries, gzip, declared charsets.

Never raises for plain HTTP error statuses (callers inspect them); raises
FetchError only when the network itself failed after retries.
"""
from __future__ import annotations

import gzip
import json
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)

_CONTEXT: ssl.SSLContext | None = None
_CONTEXT_TRIED = False


def default_ssl_context() -> ssl.SSLContext | None:
    """The TLS context every request uses when a caller does not pass one.

    It is built from certifi, not from OpenSSL's default store, because a
    PyInstaller bundle ships its own OpenSSL with NO certificate store: every
    HTTPS request then dies with CERTIFICATE_VERIFY_FAILED, which is exactly
    how the packaged app's scans returned 0 postings for days while the CLI
    (which already passed a certifi context) worked.

    Pick the roots HERE rather than at each call site: one caller forgetting the
    context is the whole bug, and it fails silently. None means "certifi is not
    installed, fall back to the system store" -- the CLI prints a warning.
    """
    global _CONTEXT, _CONTEXT_TRIED
    if _CONTEXT_TRIED:
        return _CONTEXT
    _CONTEXT_TRIED = True
    try:
        import certifi
        _CONTEXT = ssl.create_default_context(cafile=certifi.where())
    except Exception:                                            # noqa: BLE001
        _CONTEXT = None
    return _CONTEXT


class FetchError(Exception):
    def __init__(self, url: str, message: str):
        super().__init__(f"{url}: {message}")
        self.url = url
        self.message = message


def ascii_url(url: str) -> str:
    """Percent-encode what a request line cannot carry.

    Boards put raw non-ASCII in their URLs -- StepStone uses an em dash, a
    non-breaking hyphen and "Women´s" -- and urllib refuses to put those bytes
    on the request line with UnicodeEncodeError. The liveness pass reported that
    as "unknown", which blamed the board for our own failure to encode.
    """
    return urllib.parse.quote(url, safe=":/?#[]@!$&'()*+,;=%")


class Fetcher:
    def __init__(self, host_delay: float = 0.6, timeout: float = 25.0, retries: int = 2,
                 user_agent: str = DEFAULT_UA, ssl_context: ssl.SSLContext | None = None):
        self.host_delay = host_delay
        self.timeout = timeout
        self.retries = retries
        self.user_agent = user_agent
        # One context for everything, certifi by default: see
        # default_ssl_context() for the bundled-app failure this prevents.
        self.ssl_context = ssl_context if ssl_context is not None else default_ssl_context()
        self.requests = 0
        self.errors: list[str] = []
        #: Informational remarks (a card skipped, a fallback used). Kept apart
        #: from errors so the health table and the scan summary do not call a
        #: note a failure -- "1 of 21 listings had no link" is not a broken board.
        self.notes: list[str] = []
        self._last: dict[str, float] = {}
        # Sources are fetched in parallel, and several of them can share a host
        # (nine company boards all sit on boards-api.greenhouse.io). The lock is
        # per host, so politeness is per host while different hosts still run at
        # the same time.
        self._host_locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    def _host_lock(self, host: str) -> threading.Lock:
        with self._locks_guard:
            return self._host_locks.setdefault(host, threading.Lock())

    def _headers(self, extra: dict | None = None) -> dict:
        h = {
            "User-Agent": self.user_agent,
            "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
            "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
            "Accept-Encoding": "gzip",
        }
        h.update(extra or {})
        return h

    def _wait(self, host: str, delay: float | None = None) -> None:
        d = self.host_delay if delay is None else delay
        last = self._last.get(host)
        if last is not None:
            wait = d - (time.time() - last)
            if wait > 0:
                time.sleep(wait)
        self._last[host] = time.time()

    def get(self, url: str, headers: dict | None = None,
            host_delay: float | None = None) -> tuple[int, str]:
        status, text, _final = self.get_final(url, headers=headers,
                                              host_delay=host_delay)
        return status, text

    def get_final(self, url: str, headers: dict | None = None,
                  host_delay: float | None = None) -> tuple[int, str, str]:
        """(status, text, the URL the request ended on).

        urllib follows redirects, and a board that sends an expired advert to its
        city page answers 200 with a page that is not the advert. Status and body
        cannot tell the two apart; the final URL can.
        """
        url = ascii_url(url)
        host = urllib.parse.urlsplit(url).netloc
        # Held across the wait AND the request: the delay must be measured from
        # the end of the previous request to that host, not from its start.
        with self._host_lock(host):
            return self._get(url, host, headers, host_delay)

    def _get(self, url: str, host: str, headers: dict | None,
             host_delay: float | None) -> tuple[int, str]:
        h = self._headers(headers)
        attempt = 0
        while True:
            attempt += 1
            self._wait(host, host_delay)
            req = urllib.request.Request(url, headers=h)
            self.requests += 1
            try:
                with urllib.request.urlopen(req, timeout=self.timeout,
                                            context=self.ssl_context) as r:
                    data = r.read()
                    if r.headers.get("Content-Encoding") == "gzip":
                        data = gzip.decompress(data)
                    # Honour the charset the server declares: myScience
                    # serves ISO-8859-15, and decoding it as UTF-8 turned
                    # every umlaut into \ufffd. No declaration -> UTF-8,
                    # which is what the other boards and feeds speak.
                    charset = r.headers.get_content_charset() or "utf-8"
                    try:
                        text = data.decode(charset, "replace")
                    except LookupError:
                        text = data.decode("utf-8", "replace")
                    return r.status, text, r.geturl()
            except urllib.error.HTTPError as e:
                body = b""
                try:
                    body = e.read()
                except Exception:
                    pass
                if e.code >= 500 and attempt <= self.retries:
                    time.sleep(1.5 * attempt)
                    continue
                return (e.code, body.decode("utf-8", "replace"),
                        getattr(e, "url", "") or url)
            except Exception as e:  # URLError, timeout, ssl, ...
                if attempt <= self.retries:
                    time.sleep(1.5 * attempt)
                    continue
                self.errors.append(f"{host}: {type(e).__name__}: {e}")
                raise FetchError(url, f"{type(e).__name__}: {e}") from e

    def post_json(self, url: str, payload: dict, host_delay: float | None = None,
                  headers: dict | None = None):
        """POST a JSON body and parse the JSON response (same retry rules).

        `headers` mirrors get_json's parameter. It exists because some APIs
        localise their response from Accept-Language, and the default header
        here is German-first (correct for the German boards, wrong for an API
        whose location strings have to be matched by an English gazetteer).
        """
        host = urllib.parse.urlsplit(url).netloc
        extra = {"Content-Type": "application/json"}
        extra.update(headers or {})
        h = self._headers(extra)
        body = json.dumps(payload).encode("utf-8")
        attempt = 0
        while True:
            attempt += 1
            self._wait(host, host_delay)
            req = urllib.request.Request(url, data=body, method="POST", headers=h)
            self.requests += 1
            try:
                with urllib.request.urlopen(req, timeout=self.timeout,
                                            context=self.ssl_context) as r:
                    data = r.read()
                    if r.headers.get("Content-Encoding") == "gzip":
                        data = gzip.decompress(data)
                    status, text = r.status, data.decode("utf-8", "replace")
                    break
            except urllib.error.HTTPError as e:
                err = b""
                try:
                    err = e.read()
                except Exception:
                    pass
                if e.code >= 500 and attempt <= self.retries:
                    time.sleep(1.5 * attempt)
                    continue
                status, text = e.code, err.decode("utf-8", "replace")
                break
            except Exception as e:
                if attempt <= self.retries:
                    time.sleep(1.5 * attempt)
                    continue
                self.errors.append(f"{host}: {type(e).__name__}: {e}")
                raise FetchError(url, f"{type(e).__name__}: {e}") from e
        if status != 200:
            raise FetchError(url, f"HTTP {status}")
        try:
            return json.loads(text)
        except ValueError as e:
            raise FetchError(url, f"invalid JSON: {e}")

    def get_json(self, url: str, headers: dict | None = None,
                 host_delay: float | None = None):
        status, text = self.get(url, headers=headers, host_delay=host_delay)
        if status != 200:
            raise FetchError(url, f"HTTP {status}")
        try:
            return json.loads(text)
        except Exception as e:
            raise FetchError(url, f"invalid JSON: {e}") from e
