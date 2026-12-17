"""Fetch books and their descriptions from public book APIs.

Two sources are supported, both of which allow programmatic access:

* Open Library (https://openlibrary.org/developers/api) - free, no key.
* Google Books (https://developers.google.com/books) - free, optional API key.

Every source returns books in the same normalized shape:

    {
        "source": "openlibrary",
        "source_id": "/works/OL45804W",
        "title": "...",
        "authors": ["..."],
        "year": 1965,
        "cover_url": "https://..." or None,
        "description": "..." or None,
        "subjects": ["..."],
        "link": "https://...",
    }
"""
from __future__ import annotations

import asyncio
import html
import re
import time
from typing import Any

import httpx

from . import config

OPEN_LIBRARY = "https://openlibrary.org"
OL_COVERS = "https://covers.openlibrary.org/b/id/{}-M.jpg"
GOOGLE_BOOKS = "https://www.googleapis.com/books/v1"

PAGE_SIZE = 12
SOURCES = ("openlibrary", "googlebooks")


class SourceError(Exception):
    """The upstream book API failed or returned something unusable."""


# --------------------------------------------------------------------------- #
# HTTP client and a small in-memory cache
# --------------------------------------------------------------------------- #

def make_client() -> httpx.AsyncClient:
    """Create the HTTP client. Tests replace this with a mocked transport."""
    return httpx.AsyncClient(
        timeout=config.HTTP_TIMEOUT,
        headers={"User-Agent": config.USER_AGENT, "Accept": "application/json"},
        follow_redirects=True,
    )


_cache: dict[str, tuple[float, Any]] = {}
_CACHE_MAX = 2000


def _cache_get(key: str) -> Any | None:
    hit = _cache.get(key)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    _cache.pop(key, None)
    return None


def _cache_set(key: str, value: Any) -> None:
    if len(_cache) >= _CACHE_MAX:
        # Drop the oldest quarter rather than tracking LRU order.
        for k in sorted(_cache, key=lambda k: _cache[k][0])[: _CACHE_MAX // 4]:
            _cache.pop(k, None)
    _cache[key] = (time.monotonic() + config.CACHE_TTL, value)


def clear_cache() -> None:
    _cache.clear()


async def _get_json(client: httpx.AsyncClient, url: str, params: dict | None = None) -> Any:
    key = url + "?" + "&".join(f"{k}={v}" for k, v in sorted((params or {}).items()))
    cached = _cache_get(key)
    if cached is not None:
        return cached
    try:
        resp = await client.get(url, params=params)
    except httpx.HTTPError as exc:
        raise SourceError(f"Could not reach {httpx.URL(url).host}: {exc}") from exc
    if resp.status_code == 404:
        raise SourceError("Not found")
    if resp.status_code == 429:
        raise SourceError("The book service is rate limiting requests, try again in a minute")
    if resp.status_code >= 400:
        raise SourceError(f"{httpx.URL(url).host} answered HTTP {resp.status_code}")
    try:
        data = resp.json()
    except ValueError as exc:
        raise SourceError("The book service sent an unreadable answer") from exc
    _cache_set(key, data)
    return data


# --------------------------------------------------------------------------- #
# Text helpers
# --------------------------------------------------------------------------- #

_TAG = re.compile(r"<[^>]+>")
_BLANKS = re.compile(r"\n{3,}")
# Open Library descriptions often end with a "----------" block of links.
_OL_TRAILER = re.compile(r"\n-{3,}.*$", re.S)
_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")


def clean_text(value: Any) -> str | None:
    """Turn an API description (string, {"value": ...}, or HTML) into plain text."""
    if isinstance(value, dict):
        value = value.get("value")
    if not isinstance(value, str):
        return None
    text = value.replace("<br>", "\n").replace("<br/>", "\n").replace("<br />", "\n")
    text = re.sub(r"</p>\s*", "\n\n", text)
    text = html.unescape(_TAG.sub("", text))
    text = _OL_TRAILER.sub("", text)
    text = _MD_LINK.sub(r"\1", text)
    text = _BLANKS.sub("\n\n", text.replace("\r\n", "\n")).strip()
    return text or None


def _year(value: Any) -> int | None:
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        m = re.search(r"\d{4}", value)
        return int(m.group()) if m else None
    return None


def _https(url: str | None) -> str | None:
    if url and url.startswith("http://"):
        return "https://" + url[len("http://"):]
    return url


# --------------------------------------------------------------------------- #
# Open Library
# --------------------------------------------------------------------------- #

def _ol_book(doc: dict) -> dict:
    key = doc.get("key", "")
    authors = doc.get("author_name") or [a.get("name") for a in doc.get("authors", []) if a.get("name")]
    cover = doc.get("cover_i") or doc.get("cover_id")
    if not cover and doc.get("covers"):
        cover = next((c for c in doc["covers"] if isinstance(c, int) and c > 0), None)
    return {
        "source": "openlibrary",
        "source_id": key,
        "title": doc.get("title") or "Untitled",
        "authors": [a for a in authors if a],
        "year": _year(doc.get("first_publish_year") or doc.get("first_publish_date")),
        "cover_url": OL_COVERS.format(cover) if cover else None,
        "description": clean_text(doc.get("description")),
        "subjects": (doc.get("subject") or doc.get("subjects") or [])[:8],
        "link": f"{OPEN_LIBRARY}{key}" if key else OPEN_LIBRARY,
    }


async def _ol_fill_descriptions(client: httpx.AsyncClient, books: list[dict]) -> list[dict]:
    """Search and list endpoints omit descriptions, so fetch each work's record."""
    sem = asyncio.Semaphore(6)

    async def fill(book: dict) -> None:
        if book["description"] or not book["source_id"].startswith("/works/"):
            return
        async with sem:
            try:
                work = await _get_json(client, f"{OPEN_LIBRARY}{book['source_id']}.json")
            except SourceError:
                return
        book["description"] = clean_text(work.get("description"))
        if not book["subjects"]:
            book["subjects"] = (work.get("subjects") or [])[:8]

    await asyncio.gather(*(fill(b) for b in books))
    return books


_OL_FIELDS = "key,title,author_name,first_publish_year,cover_i,subject"


async def ol_search(client: httpx.AsyncClient, query: str, page: int) -> dict:
    data = await _get_json(
        client,
        f"{OPEN_LIBRARY}/search.json",
        {"q": query, "page": page, "limit": PAGE_SIZE, "fields": _OL_FIELDS},
    )
    books = [_ol_book(d) for d in data.get("docs", []) if d.get("key", "").startswith("/works/")]
    await _ol_fill_descriptions(client, books)
    total = int(data.get("numFound") or data.get("num_found") or 0)
    return {"books": books, "page": page, "has_more": page * PAGE_SIZE < total, "total": total}


async def ol_subject(client: httpx.AsyncClient, subject: str, page: int) -> dict:
    slug = re.sub(r"[^a-z0-9]+", "_", subject.lower()).strip("_") or "fiction"
    data = await _get_json(
        client,
        f"{OPEN_LIBRARY}/subjects/{slug}.json",
        {"limit": PAGE_SIZE, "offset": (page - 1) * PAGE_SIZE},
    )
    books = [_ol_book(w) for w in data.get("works", [])]
    await _ol_fill_descriptions(client, books)
    total = int(data.get("work_count") or 0)
    return {"books": books, "page": page, "has_more": page * PAGE_SIZE < total, "total": total}


async def ol_trending(client: httpx.AsyncClient, period: str, page: int) -> dict:
    period = period if period in ("daily", "weekly", "monthly", "yearly") else "daily"
    data = await _get_json(
        client,
        f"{OPEN_LIBRARY}/trending/{period}.json",
        {"limit": PAGE_SIZE, "page": page},
    )
    books = [_ol_book(w) for w in data.get("works", [])]
    await _ol_fill_descriptions(client, books)
    return {"books": books, "page": page, "has_more": len(books) == PAGE_SIZE, "total": None}


async def ol_book(client: httpx.AsyncClient, source_id: str) -> dict:
    if not re.fullmatch(r"/works/OL\d+W", source_id):
        raise SourceError("Not an Open Library work id")
    work = await _get_json(client, f"{OPEN_LIBRARY}{source_id}.json")
    book = _ol_book(work)
    # Work records list author keys, not names.
    names = []
    for ref in work.get("authors", [])[:5]:
        akey = (ref.get("author") or {}).get("key")
        if not akey:
            continue
        try:
            author = await _get_json(client, f"{OPEN_LIBRARY}{akey}.json")
            if author.get("name"):
                names.append(author["name"])
        except SourceError:
            pass
    book["authors"] = names
    return book


# --------------------------------------------------------------------------- #
# Google Books
# --------------------------------------------------------------------------- #

def _gb_book(item: dict) -> dict:
    info = item.get("volumeInfo", {})
    images = info.get("imageLinks") or {}
    return {
        "source": "googlebooks",
        "source_id": item.get("id", ""),
        "title": info.get("title") or "Untitled",
        "authors": info.get("authors") or [],
        "year": _year(info.get("publishedDate")),
        "cover_url": _https(images.get("thumbnail") or images.get("smallThumbnail")),
        "description": clean_text(info.get("description")),
        "subjects": (info.get("categories") or [])[:8],
        "link": _https(info.get("infoLink") or info.get("canonicalVolumeLink"))
        or f"https://books.google.com/books?id={item.get('id', '')}",
    }


def _gb_params(extra: dict) -> dict:
    params = dict(extra)
    if config.GOOGLE_BOOKS_API_KEY:
        params["key"] = config.GOOGLE_BOOKS_API_KEY
    return params


async def gb_search(client: httpx.AsyncClient, query: str, page: int) -> dict:
    data = await _get_json(
        client,
        f"{GOOGLE_BOOKS}/volumes",
        _gb_params({
            "q": query,
            "startIndex": (page - 1) * PAGE_SIZE,
            "maxResults": PAGE_SIZE,
            "printType": "books",
        }),
    )
    books = [_gb_book(i) for i in data.get("items", [])]
    total = int(data.get("totalItems") or 0)
    return {"books": books, "page": page, "has_more": page * PAGE_SIZE < total and bool(books), "total": total}


async def gb_subject(client: httpx.AsyncClient, subject: str, page: int) -> dict:
    return await gb_search(client, f"subject:{subject}", page)


async def gb_book(client: httpx.AsyncClient, source_id: str) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9_-]{4,32}", source_id):
        raise SourceError("Not a Google Books volume id")
    data = await _get_json(client, f"{GOOGLE_BOOKS}/volumes/{source_id}", _gb_params({}))
    return _gb_book(data)


# --------------------------------------------------------------------------- #
# Dispatch
# --------------------------------------------------------------------------- #

def _check(source: str) -> str:
    if source not in SOURCES:
        raise SourceError(f"Unknown source {source!r}, use one of {', '.join(SOURCES)}")
    return source


async def search(source: str, query: str, page: int = 1) -> dict:
    async with make_client() as client:
        if _check(source) == "googlebooks":
            return await gb_search(client, query, page)
        return await ol_search(client, query, page)


async def subject(source: str, name: str, page: int = 1) -> dict:
    async with make_client() as client:
        if _check(source) == "googlebooks":
            return await gb_subject(client, name, page)
        return await ol_subject(client, name, page)


async def trending(source: str, period: str = "daily", page: int = 1) -> dict:
    async with make_client() as client:
        if _check(source) == "googlebooks":
            # Google Books has no trending list; show recent popular fiction instead.
            return await gb_search(client, "subject:fiction", page)
        return await ol_trending(client, period, page)


async def book(source: str, source_id: str) -> dict:
    async with make_client() as client:
        if _check(source) == "googlebooks":
            return await gb_book(client, source_id)
        return await ol_book(client, source_id)
