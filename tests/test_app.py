"""Tests run offline: the book APIs are replaced with canned answers."""
import httpx
import pytest
from fastapi.testclient import TestClient

from app import config, sources

OL_SEARCH = {
    "numFound": 30,
    "docs": [
        {"key": "/works/OL1W", "title": "Dune", "author_name": ["Frank Herbert"],
         "first_publish_year": 1965, "cover_i": 123, "subject": ["Science fiction"]},
        {"key": "/works/OL2W", "title": "Children of Dune", "author_name": ["Frank Herbert"]},
    ],
}
OL_WORKS = {
    "/works/OL1W.json": {"key": "/works/OL1W", "title": "Dune",
                         "description": {"type": "/type/text", "value": "Desert planet.\n----------\nSee also: [x](https://x)"},
                         "authors": [{"author": {"key": "/authors/OL9A"}}], "covers": [123]},
    "/works/OL2W.json": {"key": "/works/OL2W", "title": "Children of Dune", "description": "Sequel."},
}
OL_SUBJECT = {"work_count": 5, "works": [
    {"key": "/works/OL1W", "title": "Dune", "authors": [{"name": "Frank Herbert"}], "cover_id": 123,
     "first_publish_year": 1965}]}
OL_TRENDING = {"works": [{"key": "/works/OL2W", "title": "Children of Dune", "author_name": ["Frank Herbert"]}]}
GB_SEARCH = {"totalItems": 1, "items": [
    {"id": "abcd1234", "volumeInfo": {"title": "Dune", "authors": ["Frank Herbert"], "publishedDate": "1990-09-01",
     "description": "<p>A <b>classic</b> &amp; more.</p>", "categories": ["Fiction"],
     "imageLinks": {"thumbnail": "http://books.google.com/x.jpg"}, "infoLink": "http://books.google.com/info"}}]}

calls = []


def handler(request: httpx.Request) -> httpx.Response:
    calls.append(str(request.url))
    host, path = request.url.host, request.url.path
    if host == "openlibrary.org":
        if path == "/search.json":
            return httpx.Response(200, json=OL_SEARCH)
        if path in OL_WORKS:
            return httpx.Response(200, json=OL_WORKS[path])
        if path == "/authors/OL9A.json":
            return httpx.Response(200, json={"name": "Frank Herbert"})
        if path.startswith("/subjects/"):
            return httpx.Response(200, json=OL_SUBJECT)
        if path.startswith("/trending/"):
            return httpx.Response(200, json=OL_TRENDING)
    if host == "www.googleapis.com":
        if path == "/books/v1/volumes":
            return httpx.Response(200, json=GB_SEARCH)
        if path == "/books/v1/volumes/abcd1234":
            return httpx.Response(200, json=GB_SEARCH["items"][0])
        if path == "/books/v1/volumes/limited1":
            return httpx.Response(429, json={})
    return httpx.Response(404, json={})


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(sources, "make_client",
                        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    sources.clear_cache()
    calls.clear()
    from app.main import app
    with TestClient(app) as c:
        yield c


def test_page_and_health(client):
    assert client.get("/healthz").json() == {"ok": True}
    r = client.get("/")
    assert r.status_code == 200 and "Booklist" in r.text
    assert client.get("/static/app.js").status_code == 200


def test_openlibrary_search_fills_descriptions(client):
    data = client.get("/api/search", params={"q": "dune"}).json()
    assert data["total"] == 30 and data["has_more"] is True
    dune = data["books"][0]
    assert dune["title"] == "Dune"
    assert dune["description"] == "Desert planet."
    assert dune["cover_url"] == "https://covers.openlibrary.org/b/id/123-M.jpg"
    assert dune["link"] == "https://openlibrary.org/works/OL1W"
    assert data["books"][1]["description"] == "Sequel."


def test_cache_avoids_refetch(client):
    client.get("/api/search", params={"q": "dune"})
    n = len(calls)
    client.get("/api/search", params={"q": "dune"})
    assert len(calls) == n


def test_subject_trending_and_details(client):
    subj = client.get("/api/subjects/science fiction").json()
    assert subj["books"][0]["authors"] == ["Frank Herbert"]
    assert any("/subjects/science_fiction.json" in u for u in calls)
    trend = client.get("/api/trending").json()
    assert trend["books"][0]["description"] == "Sequel."
    book = client.get("/api/book", params={"source": "openlibrary", "id": "/works/OL1W"}).json()
    assert book["authors"] == ["Frank Herbert"] and book["library_id"] is None


def test_google_books(client):
    data = client.get("/api/search", params={"q": "dune", "source": "googlebooks"}).json()
    b = data["books"][0]
    assert b["description"] == "A classic & more."
    assert b["cover_url"].startswith("https://") and b["year"] == 1990


def test_errors(client):
    assert client.get("/api/search", params={"q": "x", "source": "nope"}).status_code == 400
    assert client.get("/api/book", params={"source": "openlibrary", "id": "../etc"}).status_code == 400
    r = client.get("/api/book", params={"source": "googlebooks", "id": "limited1"})
    assert r.status_code == 502 and "rate limiting" in r.json()["detail"]


def test_library_and_notes(client):
    r = client.post("/api/library", json={"source": "openlibrary", "source_id": "/works/OL1W", "title": "Dune",
                                          "authors": ["Frank Herbert"], "cover_url": "javascript:alert(1)"})
    assert r.status_code == 201
    book = r.json()["book"]
    assert r.json()["created"] and book["description"] == "Desert planet."  # fetched on add
    assert book["cover_url"] is None  # unsafe URL dropped
    again = client.post("/api/library", json={"source": "openlibrary", "source_id": "/works/OL1W", "title": "Dune"})
    assert again.json()["created"] is False

    bid = book["id"]
    assert client.patch(f"/api/library/{bid}", json={"status": "reading", "rating": 4}).json()["rating"] == 4
    assert client.patch(f"/api/library/{bid}", json={"rating": 9}).status_code == 422

    note = client.post(f"/api/library/{bid}/notes", json={"body": "Spice must flow"}).json()
    assert client.put(f"/api/notes/{note['id']}", json={"body": "Fear is the mind-killer"}).json()["body"].startswith("Fear")
    detail = client.get(f"/api/library/{bid}").json()
    assert [n["body"] for n in detail["notes"]] == ["Fear is the mind-killer"]

    lib = client.get("/api/library", params={"status": "reading"}).json()["books"]
    assert lib[0]["note_count"] == 1
    assert client.get("/api/library", params={"q": "herbert"}).json()["books"]
    assert client.get("/api/book", params={"source": "openlibrary", "id": "/works/OL1W"}).json()["library_id"] == bid

    assert client.delete(f"/api/library/{bid}").status_code == 204
    assert client.get(f"/api/library/{bid}").status_code == 404
    assert client.delete(f"/api/notes/{note['id']}").status_code == 404  # removed with the book
