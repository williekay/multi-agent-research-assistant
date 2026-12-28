"""Source loading: a local corpus directory, plus optional URLs."""

from __future__ import annotations

import html
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from .retry import TransientError, retry_call

SUPPORTED_SUFFIXES = {".md", ".txt"}


@dataclass
class Document:
    source_id: str
    title: str
    text: str
    origin: str  # file path or URL the text came from
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "source_id": self.source_id,
            "title": self.title,
            "text": self.text,
            "origin": self.origin,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Document":
        return cls(
            source_id=data["source_id"],
            title=data["title"],
            text=data["text"],
            origin=data["origin"],
            metadata=data.get("metadata", {}),
        )


def _title_from(text: str, fallback: str) -> str:
    for line in text.splitlines():
        stripped = line.strip().lstrip("#").strip()
        if stripped:
            return stripped
    return fallback


def load_corpus(directory: str | Path) -> list[Document]:
    """Load every .md/.txt file in ``directory``, sorted by filename."""
    root = Path(directory)
    if not root.is_dir():
        raise FileNotFoundError(f"corpus directory not found: {root}")
    documents: list[Document] = []
    for path in sorted(root.iterdir()):
        if path.is_file() and path.suffix.lower() in SUPPORTED_SUFFIXES:
            raw = path.read_text(encoding="utf-8")
            # Drop markdown heading lines from the body so headings do not
            # bleed into extracted sentences; the title is kept separately.
            body = "\n".join(
                line for line in raw.splitlines() if not line.lstrip().startswith("#")
            ).strip()
            documents.append(
                Document(
                    source_id=path.stem,
                    title=_title_from(raw, path.stem),
                    text=body,
                    origin=str(path),
                )
            )
    if not documents:
        raise ValueError(f"no .md/.txt documents found in corpus: {root}")
    return documents


_TAG_RE = re.compile(r"<[^>]+>")
_SCRIPT_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)


def html_to_text(raw: str) -> str:
    without_scripts = _SCRIPT_RE.sub(" ", raw)
    text = _TAG_RE.sub(" ", without_scripts)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def fetch_url(url: str, *, timeout: float = 15.0, max_attempts: int = 3) -> Document:
    """Fetch one URL as a Document, retrying transient network failures."""

    def attempt() -> Document:
        request = urllib.request.Request(url, headers={"User-Agent": "research-assistant/0.1"})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                charset = response.headers.get_content_charset() or "utf-8"
                raw = response.read().decode(charset, errors="replace")
        except urllib.error.HTTPError as exc:
            if exc.code >= 500:
                raise TransientError(f"HTTP {exc.code} fetching {url}") from exc
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            raise TransientError(f"network error fetching {url}: {exc}") from exc
        text = html_to_text(raw) if "<" in raw[:200] else raw
        slug = re.sub(r"[^a-z0-9]+", "-", url.lower()).strip("-")[-60:]
        return Document(source_id=f"url-{slug}", title=_title_from(text, url), text=text, origin=url)

    return retry_call(attempt, max_attempts=max_attempts)
