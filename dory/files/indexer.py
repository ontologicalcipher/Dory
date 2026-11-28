"""Incremental SQLite file indexer for explicitly authorized workspace folders."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from dory.storage.sqlite_store import DoryDatabase, utc_now_iso
from .exceptions import DoryFileError, UnauthorizedPathError
from .policy import FilePolicy
from .reader import FileReader, compute_sha256


@dataclass(frozen=True)
class AuthorizedFolder:
    """Represents an explicitly authorized folder registered with Dory."""

    id: int
    root_path: str
    label: str
    authorized_at: str
    enabled: bool = True


@dataclass
class IndexReport:
    """Summary returned after an indexing or incremental re-indexing run."""

    folders_scanned: int = 0
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    removed: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)
    duration_ms: float = 0.0

    @property
    def total_indexed(self) -> int:
        return self.added + self.updated + self.unchanged


class FileIndexer:
    """Manages folder authorization and incremental file metadata + FTS5 indexing."""

    def __init__(
        self,
        db: DoryDatabase,
        policy: FilePolicy | None = None,
        reader: FileReader | None = None,
    ) -> None:
        self._db = db
        self.policy = policy or FilePolicy()
        self.reader = reader or FileReader(self.policy)

    # --- Explicit Folder Authorization ---

    def authorize_folder(self, folder_path: str | Path, label: str | None = None) -> AuthorizedFolder:
        """Explicitly authorize a folder for indexing and reading."""
        resolved = self.policy.validate_folder_for_authorization(folder_path)
        folder_label = (label or resolved.name).strip() or resolved.name
        now = utc_now_iso()
        with self._db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO authorized_folders(root_path, label, authorized_at, enabled)
                VALUES (?, ?, ?, 1)
                ON CONFLICT(root_path) DO UPDATE SET
                    label = excluded.label,
                    enabled = 1
                """,
                (str(resolved), folder_label, now),
            )
            row = conn.execute(
                "SELECT id, root_path, label, authorized_at, enabled FROM authorized_folders WHERE root_path = ?",
                (str(resolved),),
            ).fetchone()
        return AuthorizedFolder(
            id=row["id"],
            root_path=row["root_path"],
            label=row["label"],
            authorized_at=row["authorized_at"],
            enabled=bool(row["enabled"]),
        )

    def revoke_folder(self, folder_path: str | Path, remove_index: bool = True) -> bool:
        """Revoke authorization for a folder and optionally remove its indexed entries."""
        resolved = str(Path(folder_path).expanduser().resolve())
        with self._db.transaction() as conn:
            row = conn.execute(
                "SELECT id FROM authorized_folders WHERE root_path = ?",
                (resolved,),
            ).fetchone()
            if row is None:
                return False
            folder_id = row["id"]
            if remove_index:
                paths = [
                    r["path"]
                    for r in conn.execute(
                        "SELECT path FROM indexed_files WHERE folder_id = ?",
                        (folder_id,),
                    ).fetchall()
                ]
                for p in paths:
                    conn.execute("DELETE FROM file_contents_fts WHERE path = ?", (p,))
                conn.execute("DELETE FROM authorized_folders WHERE id = ?", (folder_id,))
            else:
                conn.execute("UPDATE authorized_folders SET enabled = 0 WHERE id = ?", (folder_id,))
        return True

    def list_authorized_folders(self, include_disabled: bool = False) -> list[AuthorizedFolder]:
        sql = "SELECT id, root_path, label, authorized_at, enabled FROM authorized_folders"
        if not include_disabled:
            sql += " WHERE enabled = 1"
        sql += " ORDER BY id ASC"
        rows = self._db.query_all(sql)
        return [
            AuthorizedFolder(
                id=r["id"],
                root_path=r["root_path"],
                label=r["label"],
                authorized_at=r["authorized_at"],
                enabled=bool(r["enabled"]),
            )
            for r in rows
        ]

    def authorized_roots(self) -> list[Path]:
        return [Path(f.root_path) for f in self.list_authorized_folders()]

    # --- Incremental Indexing ---

    def index_all(self) -> IndexReport:
        """Incrementally index all explicitly authorized folders. Does nothing if none are authorized."""
        start = time.perf_counter()
        folders = self.list_authorized_folders()
        combined = IndexReport()
        for folder in folders:
            report = self.index_folder(folder.root_path)
            combined.folders_scanned += report.folders_scanned
            combined.added += report.added
            combined.updated += report.updated
            combined.unchanged += report.unchanged
            combined.removed += report.removed
            combined.skipped += report.skipped
            combined.errors.extend(report.errors)
        combined.duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
        return combined

    def index_folder(self, folder_path: str | Path) -> IndexReport:
        """Incrementally index a single explicitly authorized folder."""
        start = time.perf_counter()
        resolved = str(Path(folder_path).expanduser().resolve())
        folder_row = self._db.query_one(
            "SELECT id, root_path, enabled FROM authorized_folders WHERE root_path = ? AND enabled = 1",
            (resolved,),
        )
        if folder_row is None:
            raise UnauthorizedPathError(
                f"Folder '{resolved}' is not authorized. Call authorize_folder() first."
            )

        folder_id = folder_row["id"]
        root = Path(folder_row["root_path"])
        report = IndexReport(folders_scanned=1)

        existing_rows = self._db.query_all(
            "SELECT id, path, size_bytes, mtime_ns, sha256 FROM indexed_files WHERE folder_id = ?",
            (folder_id,),
        )
        existing_map = {r["path"]: r for r in existing_rows}
        seen_paths: set[str] = set()

        for current_root, dirnames, filenames in os.walk(root, followlinks=False):
            current_path = Path(current_root)
            # Prune excluded directories in-place so os.walk never descends into them
            dirnames[:] = [
                d
                for d in sorted(dirnames)
                if not (current_path / d).is_symlink()
                and not self.policy.is_dir_excluded(current_path / d)
            ]

            for filename in sorted(filenames):
                file_path = current_path / filename
                if file_path.is_symlink():
                    report.skipped += 1
                    continue

                resolved_file = file_path.resolve()
                # Ensure symlink/path cannot escape authorized root
                try:
                    resolved_file.relative_to(root)
                except ValueError:
                    report.skipped += 1
                    continue

                reason = self.policy.exclusion_reason(resolved_file, check_content=False, root=root)
                if reason is not None:
                    report.skipped += 1
                    continue

                try:
                    stat = resolved_file.stat()
                except OSError as exc:
                    report.errors.append(f"{resolved_file}: {exc}")
                    continue

                file_key = str(resolved_file)
                prev = existing_map.get(file_key)

                # Fast path: size and mtime_ns unchanged -> skip hashing & re-reading
                if (
                    prev is not None
                    and prev["size_bytes"] == stat.st_size
                    and prev["mtime_ns"] == stat.st_mtime_ns
                ):
                    seen_paths.add(file_key)
                    report.unchanged += 1
                    continue

                # Content check for binary sniffing before reading
                content_reason = self.policy.exclusion_reason(
                    resolved_file, check_content=True, root=root
                )
                if content_reason is not None:
                    report.skipped += 1
                    continue

                # Check SHA-256 to avoid unnecessary FTS rebuild on touch-only changes
                try:
                    new_sha = compute_sha256(resolved_file)
                except OSError as exc:
                    report.errors.append(f"{resolved_file}: {exc}")
                    continue

                if prev is not None and prev["sha256"] == new_sha:
                    with self._db.transaction() as conn:
                        conn.execute(
                            "UPDATE indexed_files SET size_bytes = ?, mtime_ns = ?, indexed_at = ? WHERE id = ?",
                            (stat.st_size, stat.st_mtime_ns, utc_now_iso(), prev["id"]),
                        )
                    seen_paths.add(file_key)
                    report.unchanged += 1
                    continue

                try:
                    self._upsert_single_file(folder_id, root, resolved_file, stat)
                    seen_paths.add(file_key)
                    if prev is None:
                        report.added += 1
                    else:
                        report.updated += 1
                except DoryFileError as exc:
                    report.skipped += 1
                    report.errors.append(f"{resolved_file}: {exc}")
                except Exception as exc:
                    report.errors.append(f"{resolved_file}: {exc}")

        # Remove stale entries for deleted or newly excluded files
        stale_paths = [p for p in existing_map.keys() if p not in seen_paths]
        if stale_paths:
            with self._db.transaction() as conn:
                for stale in stale_paths:
                    conn.execute("DELETE FROM file_contents_fts WHERE path = ?", (stale,))
                    conn.execute("DELETE FROM indexed_files WHERE path = ?", (stale,))
            report.removed = len(stale_paths)

        report.duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
        return report

    def reindex_file(self, file_path: str | Path) -> str:
        """Incrementally re-index a single file without scanning its parent folder.

        Returns one of: 'added', 'updated', 'unchanged', 'removed'.
        """
        resolved = Path(file_path).expanduser().resolve()
        folders = self.list_authorized_folders()
        matched_folder: AuthorizedFolder | None = None
        for folder in folders:
            root = Path(folder.root_path)
            try:
                resolved.relative_to(root)
                matched_folder = folder
                break
            except ValueError:
                continue

        if matched_folder is None:
            raise UnauthorizedPathError(
                f"File '{resolved}' is not inside any explicitly authorized folder."
            )

        root = Path(matched_folder.root_path)
        file_key = str(resolved)
        prev = self._db.query_one(
            "SELECT id, size_bytes, mtime_ns, sha256 FROM indexed_files WHERE path = ?",
            (file_key,),
        )

        # If file was deleted or is now excluded, remove from index
        if not resolved.exists() or self.policy.exclusion_reason(resolved, check_content=True, root=root) is not None:
            if prev is not None:
                with self._db.transaction() as conn:
                    conn.execute("DELETE FROM file_contents_fts WHERE path = ?", (file_key,))
                    conn.execute("DELETE FROM indexed_files WHERE path = ?", (file_key,))
                return "removed"
            return "unchanged"

        stat = resolved.stat()
        if (
            prev is not None
            and prev["size_bytes"] == stat.st_size
            and prev["mtime_ns"] == stat.st_mtime_ns
        ):
            return "unchanged"

        new_sha = compute_sha256(resolved)
        if prev is not None and prev["sha256"] == new_sha:
            with self._db.transaction() as conn:
                conn.execute(
                    "UPDATE indexed_files SET size_bytes = ?, mtime_ns = ?, indexed_at = ? WHERE id = ?",
                    (stat.st_size, stat.st_mtime_ns, utc_now_iso(), prev["id"]),
                )
            return "unchanged"

        self._upsert_single_file(matched_folder.id, root, resolved, stat)
        return "added" if prev is None else "updated"

    def _upsert_single_file(
        self,
        folder_id: int,
        root: Path,
        resolved_file: Path,
        stat: os.stat_result,
    ) -> None:
        fc = self.reader.read_file(resolved_file, authorized_roots=[root])
        preview = fc.content[:240].replace("\n", " ").strip()
        now = utc_now_iso()
        with self._db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO indexed_files (
                    folder_id, path, rel_path, filename, extension,
                    size_bytes, mtime_ns, sha256, line_count, char_count,
                    content_preview, indexed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    folder_id = excluded.folder_id,
                    rel_path = excluded.rel_path,
                    filename = excluded.filename,
                    extension = excluded.extension,
                    size_bytes = excluded.size_bytes,
                    mtime_ns = excluded.mtime_ns,
                    sha256 = excluded.sha256,
                    line_count = excluded.line_count,
                    char_count = excluded.char_count,
                    content_preview = excluded.content_preview,
                    indexed_at = excluded.indexed_at
                """,
                (
                    folder_id,
                    fc.path,
                    fc.rel_path,
                    fc.filename,
                    fc.extension,
                    stat.st_size,
                    stat.st_mtime_ns,
                    fc.sha256,
                    fc.line_count,
                    fc.char_count,
                    preview,
                    now,
                ),
            )
            conn.execute("DELETE FROM file_contents_fts WHERE path = ?", (fc.path,))
            conn.execute(
                "INSERT INTO file_contents_fts(path, rel_path, filename, content) VALUES (?, ?, ?, ?)",
                (fc.path, fc.rel_path, fc.filename, fc.content),
            )

    def get_file_metadata(self, file_path: str | Path) -> dict | None:
        resolved = str(Path(file_path).expanduser().resolve())
        row = self._db.query_one(
            """
            SELECT f.path, f.rel_path, f.filename, f.extension, f.size_bytes,
                   f.mtime_ns, f.sha256, f.line_count, f.char_count,
                   f.content_preview, f.indexed_at, af.root_path AS folder_root
            FROM indexed_files f
            JOIN authorized_folders af ON af.id = f.folder_id
            WHERE f.path = ? AND af.enabled = 1
            """,
            (resolved,),
        )
        return dict(row) if row is not None else None

    def list_indexed_files(self, folder_path: str | Path | None = None) -> list[dict]:
        if folder_path is not None:
            resolved = str(Path(folder_path).expanduser().resolve())
            rows = self._db.query_all(
                """
                SELECT f.path, f.rel_path, f.filename, f.extension, f.size_bytes,
                       f.sha256, f.line_count, f.indexed_at
                FROM indexed_files f
                JOIN authorized_folders af ON af.id = f.folder_id
                WHERE af.root_path = ? AND af.enabled = 1
                ORDER BY f.rel_path ASC
                """,
                (resolved,),
            )
        else:
            rows = self._db.query_all(
                """
                SELECT f.path, f.rel_path, f.filename, f.extension, f.size_bytes,
                       f.sha256, f.line_count, f.indexed_at
                FROM indexed_files f
                JOIN authorized_folders af ON af.id = f.folder_id
                WHERE af.enabled = 1
                ORDER BY f.path ASC
                """
            )
        return [dict(r) for r in rows]
