# Booklist

A small website for finding books you might want to read and keeping a personal reading library.

- **Discover:** search by title, author or topic, browse by subject (fantasy, history, science…), or see what's trending. Titles, covers and introductions are fetched live from public book APIs.
- **My library:** add any book with one click, set its status (want to read, reading, read, dropped), rate it, and write as many notes as you like.

## Where the book data comes from

| Source | Used for | Key needed |
|---|---|---|
| [Open Library](https://openlibrary.org/developers/api) (default) | search, subjects, trending, introductions | no |
| [Google Books](https://developers.google.com/books/docs/v1/using) | search, subjects, introductions | optional (`GOOGLE_BOOKS_API_KEY` raises the rate limit) |

You can switch source from the drop-down next to the search box. Goodreads is not used: it closed its public API in 2020 and its terms of use don't allow scraping, so these two open APIs give the same kind of data (titles, authors, covers, descriptions) without breaking anything.

Results are cached in memory for 30 minutes (`CACHE_TTL`) so paging back and forth is fast and the APIs aren't hammered. When you add a book to your library its introduction is saved too, so your library works even if the APIs are down.

## Tech

- Python 3.12, [FastAPI](https://fastapi.tiangolo.com/), [httpx](https://www.python-httpx.org/)
- SQLite for the library and notes (one file, `booklist.db`, in `DATA_DIR`)
- Plain HTML/CSS/JavaScript front end (no build step), with light and dark mode

```
app/
  main.py      # API routes + serves the web page
  sources.py   # Open Library and Google Books clients
  db.py        # SQLite library and notes
  config.py    # settings from environment variables
  static/      # index.html, app.js, style.css
tests/         # offline tests (book APIs are mocked)
Dockerfile
docker-compose.yml
```

## Run with Docker (recommended)

You need [Docker](https://docs.docker.com/get-docker/) with the Compose plugin.

```bash
git clone https://github.com/hanbinguo/booklist.git
cd booklist
docker compose up -d --build
```

Open http://localhost:8000.

Useful commands:

```bash
docker compose logs -f          # follow the logs
docker compose ps               # status (shows "healthy" once it's up)
docker compose down             # stop (your library is kept)
docker compose up -d --build    # update after a git pull
```

Your library lives in the named volume `booklist-data`, so it survives restarts, rebuilds and upgrades. `docker compose down -v` deletes it, so only use `-v` if you want to start over.

### Settings

Copy `.env.example` to `.env` and edit it; Compose reads it automatically.

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `8000` | Port on your machine |
| `BOOK_SOURCE` | `openlibrary` | Default source: `openlibrary` or `googlebooks` |
| `GOOGLE_BOOKS_API_KEY` | empty | Optional Google Books key |
| `CACHE_TTL` | `1800` | Seconds to cache API results |

### Without Compose

```bash
docker build -t booklist .
docker run -d --name booklist -p 8000:8000 -v booklist-data:/data --restart unless-stopped booklist
```

### Back up your library

```bash
docker compose cp booklist:/data/booklist.db ./booklist-backup.db
```

## Deploy to a server or the cloud

The image is self-contained, listens on port **8000**, reports health at **`/healthz`**, and keeps all data in **`/data`**. Any container host works as long as `/data` is on persistent storage.

**A Linux server or VPS (simplest).** Install Docker, clone the repo, and run `docker compose up -d --build` as above. To put it on a domain with HTTPS, place a reverse proxy in front, for example [Caddy](https://caddyserver.com/):

```
books.example.com {
    reverse_proxy localhost:8000
}
```

The app has no login, so if the server is reachable from the internet, protect it: add `basic_auth` in Caddy (or your proxy), keep it on a private network/VPN, or bind it to localhost only by setting `PORT=127.0.0.1:8000`.

**Push the image to a registry** (needed by most cloud services):

```bash
docker build -t ghcr.io/hanbinguo/booklist:latest .
docker push ghcr.io/hanbinguo/booklist:latest
```

**Cloud container services.** Use the image above, container port 8000, health check path `/healthz`, and attach a persistent volume at `/data`:

- *Fly.io:* `fly launch` (it detects the Dockerfile), then `fly volumes create booklist_data --size 1` and mount it at `/data` in `fly.toml`.
- *Render / Railway:* create a web service from this repo (Docker), add a disk/volume mounted at `/data`.
- *Google Cloud Run / AWS App Runner / Azure Container Apps:* these scale to zero and their default disk is temporary, so mount a persistent volume (Cloud Run: Cloud Storage or Filestore volume mount; Azure: Azure Files) at `/data`, and keep it to **one instance** because SQLite is a single-writer file.

Because SQLite is a single file, run one container at a time. That's plenty for a personal library.

## Run without Docker (for development)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
pytest
```

The database is created in `./data/booklist.db`.

## API

The web page uses a small JSON API you can also call directly (docs at `/docs`):

| Method | Path | What it does |
|---|---|---|
| GET | `/api/search?q=…&page=1&source=openlibrary` | Search books |
| GET | `/api/subjects/{subject}?page=1` | Browse a subject, e.g. `science_fiction` |
| GET | `/api/trending?period=daily` | Trending books (Open Library) |
| GET | `/api/book?source=…&id=…` | Full details for one book |
| GET / POST | `/api/library` | List / add books in your library |
| GET / PATCH / DELETE | `/api/library/{id}` | One library book (status, rating) |
| POST | `/api/library/{id}/notes` | Add a note |
| PUT / DELETE | `/api/notes/{id}` | Edit / delete a note |
