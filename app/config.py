"""Settings read from environment variables."""
import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
DB_PATH = Path(os.environ.get("DB_PATH", DATA_DIR / "booklist.db"))

# "openlibrary" or "googlebooks"
DEFAULT_SOURCE = os.environ.get("BOOK_SOURCE", "openlibrary")

# Optional. Google Books works without a key but is rate limited per IP.
GOOGLE_BOOKS_API_KEY = os.environ.get("GOOGLE_BOOKS_API_KEY", "")

# Seconds to keep fetched results in memory, so paging back and forth is fast.
CACHE_TTL = int(os.environ.get("CACHE_TTL", "1800"))

HTTP_TIMEOUT = float(os.environ.get("HTTP_TIMEOUT", "15"))

# Open Library asks API users to identify themselves with a User-Agent.
USER_AGENT = os.environ.get("USER_AGENT", "booklist/1.0 (personal reading list app)")
