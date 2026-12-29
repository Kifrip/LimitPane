"""Local storage shared by the panel and the optional usage monitor."""

import hashlib
import sqlite3
from pathlib import Path

HOME = Path.home()
DATA = HOME / ".local/share/agent-usage"


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()[:20]


def write(path, data):
    tmp = path.with_suffix(path.suffix + ".new")
    tmp.write_text(data)
    tmp.replace(path)


def readonly(path):
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=3)
