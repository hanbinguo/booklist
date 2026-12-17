"""Booklist: browse books from public book APIs and keep a personal library with notes."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config, db, sources

STATIC = Path(__file__).resolve().parent / "static"

Status = Literal["want_to_read", "reading", "read", "dropped"]


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    yield


app = FastAPI(title="Booklist", version="1.0.0", lifespan=lifespan)


def _source(source: Optional[str]) -> str:
    return source or config.DEFAULT_SOURCE


async def _call(coro):
    try:
        return await coro
    except sources.SourceError as exc:
        status = 404 if str(exc) == "Not found" else 502
        if "Unknown source" in str(exc) or str(exc).startswith("Not a"):
            status = 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc


# --------------------------------------------------------------------------- #
# Browsing (live data from the book APIs)
# --------------------------------------------------------------------------- #

@app.get("/api/config")
def get_config():
    return {"default_source": config.DEFAULT_SOURCE, "sources": list(sources.SOURCES)}


@app.get("/api/search")
async def search(
    q: str = Query(..., min_length=1, max_length=200),
    page: int = Query(1, ge=1, le=100),
    source: Optional[str] = None,
):
    return await _call(sources.search(_source(source), q, page))


@app.get("/api/subjects/{name}")
async def by_subject(name: str, page: int = Query(1, ge=1, le=100), source: Optional[str] = None):
    return await _call(sources.subject(_source(source), name[:80], page))


@app.get("/api/trending")
async def trending(
    period: str = "daily",
    page: int = Query(1, ge=1, le=50),
    source: Optional[str] = None,
):
    return await _call(sources.trending(_source(source), period, page))


@app.get("/api/book")
async def book_details(source: str, id: str = Query(..., max_length=64)):
    book = await _call(sources.book(source, id))
    saved = db.find_book(source, id)
    book["library_id"] = saved["id"] if saved else None
    return book


# --------------------------------------------------------------------------- #
# Library and notes (stored in SQLite)
# --------------------------------------------------------------------------- #

class BookIn(BaseModel):
    source: str = Field(..., max_length=32)
    source_id: str = Field(..., min_length=1, max_length=64)
    title: str = Field(..., min_length=1, max_length=500)
    authors: list[str] = Field(default_factory=list, max_length=20)
    year: Optional[int] = None
    cover_url: Optional[str] = Field(None, max_length=1000)
    description: Optional[str] = Field(None, max_length=20000)
    subjects: list[str] = Field(default_factory=list, max_length=20)
    link: Optional[str] = Field(None, max_length=1000)
    status: Status = "want_to_read"


class BookPatch(BaseModel):
    status: Optional[Status] = None
    rating: Optional[int] = Field(None, ge=0, le=5)


class NoteIn(BaseModel):
    body: str = Field(..., min_length=1, max_length=20000)


def _safe_url(url: Optional[str]) -> Optional[str]:
    return url if url and url.startswith("https://") else None


@app.get("/api/library")
def library(status: Optional[Status] = None, q: Optional[str] = Query(None, max_length=200)):
    return {"books": db.list_books(status, q)}


@app.post("/api/library", status_code=201)
async def add_to_library(book: BookIn):
    if book.source not in sources.SOURCES:
        raise HTTPException(400, "Unknown source")
    data = book.model_dump()
    data["cover_url"] = _safe_url(data["cover_url"])
    data["link"] = _safe_url(data["link"])
    if not data.get("description"):
        # Grab the full record so the library keeps the introduction offline.
        try:
            full = await sources.book(book.source, book.source_id)
            data["description"] = full.get("description")
            data["subjects"] = data["subjects"] or full.get("subjects", [])
        except sources.SourceError:
            pass
    saved, created = db.add_book(data)
    return {"book": saved, "created": created}


@app.get("/api/library/{book_id}")
def library_book(book_id: int):
    book = db.get_book(book_id)
    if not book:
        raise HTTPException(404, "Book not in library")
    return book


@app.patch("/api/library/{book_id}")
def update_library_book(book_id: int, patch: BookPatch):
    book = db.update_book(book_id, patch.model_dump(exclude_unset=True))
    if not book:
        raise HTTPException(404, "Book not in library")
    return book


@app.delete("/api/library/{book_id}", status_code=204)
def remove_from_library(book_id: int):
    if not db.delete_book(book_id):
        raise HTTPException(404, "Book not in library")


@app.post("/api/library/{book_id}/notes", status_code=201)
def add_note(book_id: int, note: NoteIn):
    saved = db.add_note(book_id, note.body.strip())
    if not saved:
        raise HTTPException(404, "Book not in library")
    return saved


@app.put("/api/notes/{note_id}")
def edit_note(note_id: int, note: NoteIn):
    saved = db.update_note(note_id, note.body.strip())
    if not saved:
        raise HTTPException(404, "Note not found")
    return saved


@app.delete("/api/notes/{note_id}", status_code=204)
def delete_note(note_id: int):
    if not db.delete_note(note_id):
        raise HTTPException(404, "Note not found")


# --------------------------------------------------------------------------- #
# Health check and the web page
# --------------------------------------------------------------------------- #

@app.get("/healthz")
def healthz():
    with db.connect() as conn:
        conn.execute("SELECT 1")
    return {"ok": True}


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")
