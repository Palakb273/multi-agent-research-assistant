"""Turn an uploaded PDF into searchable passages ("chunks").

WHY chunks: a whole PDF is far too long to put in a prompt, and search works
better on passages about one thing. Chunks overlap a little so a sentence cut
at a boundary still appears whole in one of them.
"""

import io
import re

from pypdf import PdfReader

CHUNK_CHARS = 800
OVERLAP_CHARS = 150
MAX_PAGES = 60          # keeps uploads, embedding time and memory bounded


class DocumentError(ValueError):
    """The file can't be used (not a PDF, no text, too long)."""


def extract_pages(pdf_bytes: bytes) -> list[tuple[int, str]]:
    """[(page_number, text)] for pages that contain text."""
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
    except Exception as e:
        raise DocumentError("This file could not be read as a PDF.") from e
    if len(reader.pages) > MAX_PAGES:
        raise DocumentError(f"PDFs can have at most {MAX_PAGES} pages.")
    pages = []
    for number, page in enumerate(reader.pages, 1):
        text = " ".join((page.extract_text() or "").split())
        if text:
            pages.append((number, text))
    if not pages:
        raise DocumentError("No text found in this PDF (scanned images aren't supported).")
    return pages


def chunk_pages(pages: list[tuple[int, str]]) -> list[dict]:
    """Split each page into overlapping chunks, breaking at sentence ends where possible."""
    chunks = []
    for page, text in pages:
        start = 0
        while start < len(text):
            end = min(start + CHUNK_CHARS, len(text))
            if end < len(text):
                # Prefer to end at the last sentence boundary inside the window.
                cut = max((m.end() for m in re.finditer(r"[.!?]\s", text[start:end])), default=0)
                if cut > CHUNK_CHARS // 2:
                    end = start + cut
            chunks.append({"chunk_index": len(chunks), "page": page, "content": text[start:end].strip()})
            if end >= len(text):
                break
            start = end - OVERLAP_CHARS
    return chunks
