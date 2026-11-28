"""SQLite FTS5 filename & content search with line-numbered source excerpts."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from dory.storage.sqlite_store import DoryDatabase
from .reader import FileReader

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")


@dataclass(frozen=True)
class FileExcerpt:
    """A grounded excerpt from an indexed local file with exact line numbers."""

    file_path: str
    rel_path: str
    filename: str
    start_line: int
    end_line: int
    excerpt: str
    match_type: str  # "content", "filename", or "both"
    score: float


@dataclass(frozen=True)
class GroundedContext:
    """Structured local file context and citations ready for Dory Core."""

    query: str
    excerpts: list[FileExcerpt] = field(default_factory=list)
    local_only: bool = True

    def format_prompt_context(self, max_chars: int = 6000) -> str:
        """Render excerpts with explicit source paths and line numbers for local answering."""
        if not self.excerpts:
            return ""
        blocks: list[str] = []
        used = 0
        for item in self.excerpts:
            header = f"[Source: {item.rel_path} (lines {item.start_line}-{item.end_line})]\n"
            body = item.excerpt.rstrip() + "\n"
            block = header + body
            if used + len(block) > max_chars and blocks:
                break
            blocks.append(block)
            used += len(block)
        return "\n".join(blocks)


def _tokenize_query(query: str) -> list[str]:
    return [tok for tok in _TOKEN_RE.findall(query) if tok]


def _build_fts_query(query: str, column: str | None = None) -> str:
    tokens = _tokenize_query(query)
    if not tokens:
        return ""
    if column:
        parts = [f'{column}:"{tok}"*' for tok in tokens]
    else:
        parts = [f'"{tok}"*' for tok in tokens]
    return " AND ".join(parts)


def extract_relevant_excerpt(
    content: str,
    query: str,
    context_lines: int = 2,
    max_lines: int = 12,
) -> tuple[int, int, str]:
    """Locate the highest-density matching line window and return `(start_line, end_line, excerpt)`."""
    lines = content.splitlines()
    if not lines:
        return 1, 1, ""

    tokens = [t.lower() for t in _tokenize_query(query)]
    best_idx = 0
    best_score = -1

    if tokens:
        for idx, line in enumerate(lines):
            lower = line.lower()
            score = sum(1 for tok in tokens if tok in lower)
            if score > best_score:
                best_score = score
                best_idx = idx
                if score == len(tokens):
                    break

    if best_score <= 0:
        start_idx = 0
        end_idx = min(len(lines), max_lines)
    else:
        start_idx = max(0, best_idx - context_lines)
        end_idx = min(len(lines), best_idx + context_lines + 1)
        if (end_idx - start_idx) > max_lines:
            end_idx = start_idx + max_lines

    excerpt_lines = [
        f"{line_no}: {lines[line_no - 1]}"
        for line_no in range(start_idx + 1, end_idx + 1)
    ]
    return start_idx + 1, end_idx, "\n".join(excerpt_lines)


class FileSearchEngine:
    """Searches indexed filenames and file contents in SQLite FTS5."""

    def __init__(self, db: DoryDatabase, reader: FileReader) -> None:
        self._db = db
        self._reader = reader

    def search(
        self,
        query: str,
        mode: str = "all",
        folder_path: str | Path | None = None,
        extensions: Iterable[str] | None = None,
        limit: int = 10,
        context_lines: int = 2,
    ) -> list[FileExcerpt]:
        """Search authorized, indexed files by filename, content, or both.

        `mode` must be one of: `"all"`, `"filename"`, `"content"`.
        """
        cleaned = query.strip()
        if not cleaned or limit <= 0:
            return []
        if mode not in {"all", "filename", "content"}:
            raise ValueError("mode must be one of 'all', 'filename', or 'content'")

        ext_filter = {
            (e if e.startswith(".") else f".{e}").lower()
            for e in (extensions or [])
            if e.strip()
        }
        folder_resolved = (
            str(Path(folder_path).expanduser().resolve()) if folder_path is not None else None
        )

        candidates: dict[str, dict] = {}

        # 1. Filename LIKE search (handles partial filenames like 'dory_mod' or 'train.tx')
        if mode in {"all", "filename"}:
            like_pattern = f"%{cleaned.lower()}%"
            rows = self._db.query_all(
                """
                SELECT f.path, f.rel_path, f.filename, f.extension, af.root_path,
                       fts.content
                FROM indexed_files f
                JOIN authorized_folders af ON af.id = f.folder_id
                JOIN file_contents_fts fts ON fts.path = f.path
                WHERE af.enabled = 1
                  AND (LOWER(f.filename) LIKE ? OR LOWER(f.rel_path) LIKE ?)
                ORDER BY LENGTH(f.filename) ASC
                LIMIT ?
                """,
                (like_pattern, like_pattern, limit * 3),
            )
            for row in rows:
                if not self._matches_filters(row, folder_resolved, ext_filter):
                    continue
                candidates[row["path"]] = {
                    "row": row,
                    "match_type": "filename",
                    "score": 2.0 if cleaned.lower() in row["filename"].lower() else 1.2,
                }

        # 2. FTS5 search over content (and filename/rel_path in 'all' mode)
        if mode in {"all", "content"}:
            fts_query = _build_fts_query(cleaned, column="content" if mode == "content" else None)
            if fts_query:
                rows = self._db.query_all(
                    """
                    SELECT f.path, f.rel_path, f.filename, f.extension, af.root_path,
                           fts.content, bm25(file_contents_fts, 0.0, 2.0, 3.0, 1.0) AS rank
                    FROM file_contents_fts fts
                    JOIN indexed_files f ON f.path = fts.path
                    JOIN authorized_folders af ON af.id = f.folder_id
                    WHERE af.enabled = 1 AND file_contents_fts MATCH ?
                    ORDER BY rank ASC
                    LIMIT ?
                    """,
                    (fts_query, limit * 3),
                )
                for row in rows:
                    if not self._matches_filters(row, folder_resolved, ext_filter):
                        continue
                    # bm25 returns negative/smaller values for better matches
                    fts_score = max(0.1, 1.0 / (1.0 + abs(float(row["rank"]))))
                    existing = candidates.get(row["path"])
                    if existing is not None:
                        existing["match_type"] = "both"
                        existing["score"] += fts_score + 1.0
                    else:
                        candidates[row["path"]] = {
                            "row": row,
                            "match_type": "content",
                            "score": fts_score,
                        }

        # Sort highest score first and build grounded excerpts
        ordered = sorted(candidates.values(), key=lambda item: item["score"], reverse=True)[:limit]
        results: list[FileExcerpt] = []
        for item in ordered:
            row = item["row"]
            start_line, end_line, excerpt = extract_relevant_excerpt(
                row["content"], cleaned, context_lines=context_lines
            )
            results.append(
                FileExcerpt(
                    file_path=row["path"],
                    rel_path=row["rel_path"],
                    filename=row["filename"],
                    start_line=start_line,
                    end_line=end_line,
                    excerpt=excerpt,
                    match_type=item["match_type"],
                    score=round(float(item["score"]), 4),
                )
            )
        return results

    def build_grounded_context(
        self,
        query: str,
        limit: int = 5,
        folder_path: str | Path | None = None,
        extensions: Iterable[str] | None = None,
    ) -> GroundedContext:
        """Return grounded source file paths and relevant excerpts for answering from files."""
        excerpts = self.search(
            query=query,
            mode="all",
            folder_path=folder_path,
            extensions=extensions,
            limit=limit,
        )
        return GroundedContext(query=query, excerpts=excerpts, local_only=True)

    @staticmethod
    def _matches_filters(row, folder_resolved: str | None, ext_filter: set[str]) -> bool:
        if folder_resolved is not None and row["root_path"] != folder_resolved:
            return False
        if ext_filter and row["extension"].lower() not in ext_filter:
            return False
        return True
