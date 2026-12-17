"""Fetch a business homepage plus a few key internal pages, safely.

Safety matters because the app will be public: anyone can type any URL, so we
refuse private/internal addresses (SSRF protection), cap page size, and time out.
"""

from __future__ import annotations

import ipaddress
import socket
import time
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36 LeakScanner/1.0"
)
MAX_BYTES = 2_000_000          # 2 MB per page is plenty for a small-business site
TIMEOUT = httpx.Timeout(12.0, connect=6.0)
MAX_EXTRA_PAGES = 4
MAX_REDIRECTS = 5

# Internal pages worth a look, by keyword in the link text or URL.
KEY_PAGE_WORDS = (
    "contact", "book", "appointment", "schedule", "pricing", "price", "rates",
    "services", "about", "review", "testimonial", "faq", "quote", "menu", "order",
    "location", "reserv",
)


class FetchError(Exception):
    """A friendly, client-safe error message (never a raw stack trace)."""


@dataclass
class Page:
    url: str
    status: int
    html: str
    seconds: float


@dataclass
class SiteFetch:
    input_url: str
    final_url: str
    homepage: Page
    extra_pages: list[Page] = field(default_factory=list)

    @property
    def all_pages(self) -> list[Page]:
        return [self.homepage, *self.extra_pages]


def normalize_url(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        raise FetchError("Please enter a website address.")
    if " " in raw:
        raise FetchError("That doesn't look like a website address.")
    if "://" not in raw:
        raw = "https://" + raw
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https"):
        raise FetchError("Only http:// and https:// websites can be scanned.")
    if not parsed.hostname or "." not in parsed.hostname:
        raise FetchError("That doesn't look like a website address.")
    return raw


def _assert_public_host(url: str) -> None:
    host = urlparse(url).hostname or ""
    if host.lower() in ("localhost",) or host.lower().endswith((".local", ".internal", ".localhost")):
        raise FetchError("That address can't be scanned.")
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        raise FetchError("Couldn't find that website. Check the spelling of the address.")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise FetchError("That address can't be scanned.")


def _get(client: httpx.Client, url: str) -> Page:
    """GET with manual redirects so every hop is checked for SSRF."""
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        _assert_public_host(current)
        start = time.perf_counter()
        with client.stream("GET", current) as resp:
            if resp.is_redirect:
                location = resp.headers.get("location")
                if not location:
                    raise FetchError("The website sent a broken redirect.")
                current = urljoin(current, location)
                continue
            ctype = resp.headers.get("content-type", "")
            if "html" not in ctype.lower():
                raise FetchError("That address isn't a web page (it returned a file or data).")
            chunks, size = [], 0
            for chunk in resp.iter_bytes():
                size += len(chunk)
                if size > MAX_BYTES:
                    break
                chunks.append(chunk)
            body = b"".join(chunks)
            encoding = resp.encoding or "utf-8"
            seconds = time.perf_counter() - start
            return Page(url=str(resp.url), status=resp.status_code,
                        html=body.decode(encoding, errors="replace"), seconds=seconds)
    raise FetchError("The website redirected too many times.")


def _pick_key_links(home: Page, limit: int) -> list[str]:
    soup = BeautifulSoup(home.html, "html.parser")
    base_host = urlparse(home.url).hostname
    seen, picks = set(), []
    for a in soup.find_all("a", href=True):
        href = urljoin(home.url, a["href"]).split("#")[0]
        parsed = urlparse(href)
        if parsed.scheme not in ("http", "https") or parsed.hostname != base_host:
            continue
        if href.rstrip("/") == home.url.rstrip("/") or href in seen:
            continue
        label = (a.get_text(" ", strip=True) + " " + parsed.path).lower()
        if any(w in label for w in KEY_PAGE_WORDS):
            seen.add(href)
            picks.append(href)
        if len(picks) >= limit:
            break
    return picks


def fetch_site(raw_url: str) -> SiteFetch:
    url = normalize_url(raw_url)
    headers = {"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"}
    with httpx.Client(headers=headers, timeout=TIMEOUT, follow_redirects=False) as client:
        try:
            home = _get(client, url)
        except FetchError:
            raise
        except httpx.TimeoutException:
            raise FetchError("The website took too long to respond.")
        except httpx.HTTPError:
            # https failed? many tiny sites are still http-only
            if url.startswith("https://"):
                try:
                    home = _get(client, "http://" + url[len("https://"):])
                except (httpx.HTTPError, FetchError):
                    raise FetchError("Couldn't connect to that website.")
            else:
                raise FetchError("Couldn't connect to that website.")

        if home.status in (401, 403, 429, 503):
            raise FetchError("This website blocks automated scans, so it can't be checked here.")
        if home.status >= 400:
            raise FetchError(f"The website returned an error page (status {home.status}).")

        extras: list[Page] = []
        for link in _pick_key_links(home, MAX_EXTRA_PAGES):
            try:
                page = _get(client, link)
                if page.status < 400:
                    extras.append(page)
            except (httpx.HTTPError, FetchError):
                continue  # extra pages are a bonus; never fail the scan over them

    return SiteFetch(input_url=url, final_url=home.url, homepage=home, extra_pages=extras)
