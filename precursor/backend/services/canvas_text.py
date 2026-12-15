"""The readable text of a canvas file, for search and for a plugin to read aloud.

An HTML or SVG canvas keeps its words between tags (scripts and styles left
out), a draw.io diagram in the ``value`` of its cells, a Mermaid diagram in its
source. Each gives a title too: the page's ``<title>``, else the canvas's name.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser

from precursor.backend.services.canvases import SUFFIXES, CanvasKind

# Elements whose content is code or metadata, not something a person reads.
_SKIPPED = frozenset({"script", "style", "noscript", "template", "defs", "metadata"})
# Block elements: their text starts a new line.
_BLOCKS = frozenset(
    {"p", "div", "li", "tr", "br", "h1", "h2", "h3", "h4", "h5", "h6", "section", "text"}
)
_DRAWIO_VALUE = re.compile(r'\bvalue="([^"]*)"')
_SPACES = re.compile(r"[ \t\r\f\v]+")


class _TextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIPPED:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in _BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIPPED:
            self._skip = max(0, self._skip - 1)
        elif tag == "title":
            self._in_title = False
        elif tag in _BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        if self._in_title:
            self.title = self.title or " ".join(data.split())
        else:
            self.parts.append(data)


def _tidy(text: str) -> str:
    lines = (_SPACES.sub(" ", line).strip() for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def markup_text(markup: str) -> tuple[str, str]:
    """``(title, text)`` of an HTML or SVG document."""
    parser = _TextParser()
    parser.feed(markup)
    parser.close()
    return parser.title, _tidy("".join(parser.parts))


def _drawio_text(xml: str) -> str:
    # A label is HTML escaped into an attribute ("&lt;b&gt;Step&lt;/b&gt;").
    labels = (markup_text(html.unescape(v))[1] for v in _DRAWIO_VALUE.findall(xml))
    return "\n".join(label for label in labels if label)


def readable_name(name: str) -> str:
    """``cycle-de-vie-tcp`` → ``Cycle de vie tcp``."""
    words = name.replace("-", " ").replace("_", " ").strip()
    return words[:1].upper() + words[1:]


def canvas_text(kind: CanvasKind, name: str, content: str) -> tuple[str, str]:
    """``(title, text)`` of a canvas of ``kind`` named ``name`` (file name or bare)."""
    if name.lower().endswith(SUFFIXES[kind]):
        name = name[: -len(SUFFIXES[kind])]
    title = ""
    if kind in ("html", "svg"):
        title, text = markup_text(content)
    elif kind == "drawio":
        text = _drawio_text(content)
    else:
        text = content.strip()
    return title or readable_name(name), text
