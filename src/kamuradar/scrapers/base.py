"""Base scraper interface and shared HTTP/HTML parsing helpers."""

from __future__ import annotations

from abc import ABC, abstractmethod
import html
import re
from typing import Callable

import httpx
from bs4 import BeautifulSoup

from kamuradar.core.models import AppSettings, JobPosting
from kamuradar.core.text_utils import clean_whitespace


DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) "
        "Gecko/20100101 Firefox/133.0"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.7,en;q=0.5",
}


def build_http_client(timeout: float = 20.0) -> httpx.Client:
    return httpx.Client(
        headers=DEFAULT_HEADERS,
        follow_redirects=True,
        timeout=httpx.Timeout(timeout, connect=10.0),
    )


_BBCODE_RE = re.compile(r"\[/?(?:b|i|u|br|p|div|span|ul|ol|li|color|size|font|url|align)[^\]]*\]", re.I)


def html_or_bbcode_to_text(raw: str) -> str:
    """Convert HTML and/or Kariyer Kapısı BBCode content into clean readable plain text."""
    if not raw:
        return ""
    unescaped = html.unescape(raw)
    # Turn common line-break BBCode into newlines before stripping tags
    unescaped = re.sub(r"\[br\s*/?\]", "\n", unescaped, flags=re.I)
    unescaped = _BBCODE_RE.sub("", unescaped)
    if "<" in unescaped and ">" in unescaped:
        soup = BeautifulSoup(unescaped, "lxml")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        text = soup.get_text("\n")
    else:
        text = unescaped
    return clean_whitespace(text)


ProgressCallback = Callable[[str], None]


class BaseScraper(ABC):
    source_id: str = ""
    display_name: str = ""
    homepage_url: str = ""
    description: str = ""

    def __init__(self) -> None:
        self.last_followup_notices: list[dict[str, str]] = []

    def reset_followup_notices(self) -> None:
        self.last_followup_notices = []

    def record_followup_notice(
        self,
        *,
        title: str,
        url: str,
        institution: str = "",
        text: str = "",
    ) -> None:
        self.last_followup_notices.append(
            {
                "source": self.source_id,
                "institution": institution,
                "title": title,
                "url": url,
                "text": text,
            }
        )

    @abstractmethod
    def fetch(
        self,
        settings: AppSettings,
        progress: ProgressCallback | None = None,
    ) -> list[JobPosting]:
        """Fetch current public job postings from this source."""
