"""Safe local reader for supported text, code, and document files."""

from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .exceptions import UnsupportedFileError
from .policy import FilePolicy


@dataclass(frozen=True)
class FileContent:
    """Structured content returned when reading an authorized local file."""

    path: str
    rel_path: str
    filename: str
    extension: str
    content: str
    line_count: int
    char_count: int
    size_bytes: int
    sha256: str
    truncated: bool = False
    format: str = "text"


def compute_sha256(path: Path) -> str:
    """Compute the SHA-256 hex digest of a file in streaming chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _extract_docx_text(path: Path) -> str:
    """Extract paragraph text from a .docx archive using only the Python stdlib."""
    try:
        with zipfile.ZipFile(path, "r") as zf:
            xml_bytes = zf.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError, OSError) as exc:
        raise UnsupportedFileError(f"Could not read DOCX file '{path}': {exc}") from exc

    root = ET.fromstring(xml_bytes)
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    paragraphs: list[str] = []
    for para in root.findall(".//w:p", ns):
        texts = [node.text for node in para.findall(".//w:t", ns) if node.text]
        if texts:
            paragraphs.append("".join(texts))
    return "\n".join(paragraphs)


def _extract_odt_text(path: Path) -> str:
    """Extract text from an OpenDocument .odt archive using only the Python stdlib."""
    try:
        with zipfile.ZipFile(path, "r") as zf:
            xml_bytes = zf.read("content.xml")
    except (zipfile.BadZipFile, KeyError, OSError) as exc:
        raise UnsupportedFileError(f"Could not read ODT file '{path}': {exc}") from exc

    root = ET.fromstring(xml_bytes)
    lines: list[str] = []
    for elem in root.iter():
        tag = elem.tag.rsplit("}", 1)[-1]
        if tag in {"p", "h"}:
            text = "".join(elem.itertext()).strip()
            if text:
                lines.append(text)
    return "\n".join(lines)


def _extract_pdf_text(path: Path) -> str:
    """Extract text from a PDF file if pypdf is installed."""
    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError as exc:
        raise UnsupportedFileError(
            "PDF reading requires optional dependency 'pypdf'. Install it or convert to text/markdown."
        ) from exc

    try:
        reader = PdfReader(str(path))
        pages = [page.extract_text() or "" for page in reader.pages]
        return "\n\n".join(p.strip() for p in pages if p.strip())
    except Exception as exc:
        raise UnsupportedFileError(f"Could not extract text from PDF '{path}': {exc}") from exc


class FileReader:
    """Reads supported text, code, and document files inside authorized folders."""

    def __init__(self, policy: FilePolicy) -> None:
        self.policy = policy

    def read_file(
        self,
        file_path: str | Path,
        authorized_roots: Iterable[Path],
        max_chars: int | None = None,
    ) -> FileContent:
        """Read and return structured content for an authorized, non-excluded file."""
        resolved, matched_root = self.policy.check_file_allowed(
            file_path,
            authorized_roots=authorized_roots,
            check_content=True,
        )
        rel_path = str(resolved.relative_to(matched_root))
        ext = resolved.suffix.lower()
        size_bytes = resolved.stat().st_size
        sha256 = compute_sha256(resolved)

        if ext == ".docx":
            text = _extract_docx_text(resolved)
            fmt = "docx"
        elif ext == ".odt":
            text = _extract_odt_text(resolved)
            fmt = "odt"
        elif ext == ".pdf":
            text = _extract_pdf_text(resolved)
            fmt = "pdf"
        else:
            try:
                text = resolved.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                text = resolved.read_text(encoding="utf-8", errors="replace")
            fmt = "text"

        truncated = False
        if max_chars is not None and len(text) > max_chars:
            text = text[:max_chars]
            truncated = True

        line_count = text.count("\n") + (1 if text else 0)
        return FileContent(
            path=str(resolved),
            rel_path=rel_path,
            filename=resolved.name,
            extension=ext,
            content=text,
            line_count=line_count,
            char_count=len(text),
            size_bytes=size_bytes,
            sha256=sha256,
            truncated=truncated,
            format=fmt,
        )
