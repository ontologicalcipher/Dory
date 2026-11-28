"""Access policy, default exclusions, and external-upload guard for Dory File Intelligence."""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from dory.storage.sqlite_store import DoryDatabase, utc_now_iso
from .exceptions import (
    ExcludedFileError,
    ExternalUploadNotApprovedError,
    UnauthorizedPathError,
)

DEFAULT_EXCLUDED_DIRS: frozenset[str] = frozenset(
    {
        # VCS & IDE metadata
        ".git",
        ".hg",
        ".svn",
        ".idea",
        ".vscode",
        # Dependencies
        "node_modules",
        ".venv",
        "venv",
        "env",
        "virtualenv",
        "site-packages",
        "vendor",
        "bower_components",
        "Pods",
        ".cargo",
        ".npm",
        ".pnpm-store",
        ".yarn",
        # Build outputs & caches
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".tox",
        ".nox",
        ".gradle",
        ".kotlin",
        "build",
        "dist",
        "target",
        "out",
        ".next",
        ".nuxt",
        "checkpoints",
        "coverage",
        "htmlcov",
        # Credential directories
        ".ssh",
        ".aws",
        ".gnupg",
        ".kube",
    }
)

DEFAULT_EXCLUDED_DIR_GLOBS: tuple[str, ...] = (
    "*.egg-info",
    ".env*",
)

DEFAULT_SECRET_FILE_PATTERNS: tuple[str, ...] = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "*.keystore",
    "*.kdbx",
    "id_rsa",
    "id_rsa.*",
    "id_ed25519",
    "id_ed25519.*",
    "id_ecdsa*",
    "id_dsa*",
    ".netrc",
    ".npmrc",
    ".pypirc",
    ".htpasswd",
    "credentials.json",
    "credentials.yaml",
    "credentials.yml",
    "secrets.json",
    "secrets.yaml",
    "secrets.yml",
    "local.properties",
    "*_secret*",
    "*secret_key*",
    "*api_key*",
    "*private_key*",
    "*service-account*.json",
    "*service_account*.json",
)

# Explicitly allow non-secret template files such as .env.example or .env.template
ALLOWED_TEMPLATE_FILENAMES: frozenset[str] = frozenset(
    {
        ".env.example",
        ".env.sample",
        ".env.template",
    }
)

DEFAULT_BINARY_EXTENSIONS: frozenset[str] = frozenset(
    {
        # Images
        ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".ico", ".tif", ".tiff", ".psd",
        # Audio / Video
        ".mp3", ".wav", ".flac", ".ogg", ".m4a", ".mp4", ".mkv", ".avi", ".mov", ".webm",
        # Archives
        ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".zst",
        # Executables / Libraries / Packages
        ".exe", ".dll", ".so", ".dylib", ".bin", ".o", ".a", ".class", ".jar", ".war",
        ".apk", ".aab", ".deb", ".rpm", ".appimage", ".dmg", ".iso", ".wasm",
        # ML models / checkpoints / data binaries
        ".pt", ".pth", ".ckpt", ".safetensors", ".gguf", ".ggml", ".onnx", ".h5", ".pb",
        ".npy", ".npz", ".parquet", ".feather", ".arrow", ".pkl", ".pickle",
        # Compiled Python / Databases / Fonts
        ".pyc", ".pyo", ".pyd", ".db", ".sqlite", ".sqlite3", ".db-wal", ".db-shm",
        ".ttf", ".otf", ".woff", ".woff2", ".eot",
    }
)

SUPPORTED_TEXT_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".txt", ".md", ".markdown", ".rst", ".org", ".adoc", ".tex",
        ".py", ".pyi", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx",
        ".kt", ".kts", ".java", ".c", ".h", ".cpp", ".hpp", ".cc", ".rs", ".go",
        ".rb", ".php", ".swift", ".scala", ".lua", ".r", ".pl",
        ".sh", ".bash", ".zsh", ".fish", ".ps1", ".bat",
        ".json", ".jsonl", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf",
        ".xml", ".html", ".htm", ".css", ".scss", ".less", ".svg",
        ".sql", ".csv", ".tsv", ".graphql", ".proto", ".gradle", ".properties",
        ".log", ".diff", ".patch",
        # Structured document formats handled by FileReader
        ".docx", ".odt", ".pdf",
    }
)

SUPPORTED_EXTENSIONLESS_FILENAMES: frozenset[str] = frozenset(
    {
        "Makefile",
        "Dockerfile",
        "README",
        "LICENSE",
        "CHANGELOG",
        "Procfile",
        "Vagrantfile",
        "CMakeLists.txt",
        ".gitignore",
        ".gitattributes",
        ".editorconfig",
    }
)


def is_likely_binary(path: Path, sample_bytes: int = 8192) -> bool:
    """Inspect the leading bytes of a file to detect binary data."""
    try:
        with path.open("rb") as fh:
            chunk = fh.read(sample_bytes)
    except OSError:
        return True
    if not chunk:
        return False
    if b"\x00" in chunk:
        return True
    control_bytes = sum(1 for b in chunk if b < 9 or (13 < b < 32))
    return (control_bytes / len(chunk)) > 0.30


@dataclass
class FilePolicy:
    """Enforces workspace boundaries, explicit folder authorization, and safe exclusions."""

    workspace_root: Path | None = None
    max_file_size_bytes: int = 2 * 1024 * 1024  # 2 MiB default ceiling
    excluded_dirs: frozenset[str] = DEFAULT_EXCLUDED_DIRS
    excluded_dir_globs: tuple[str, ...] = DEFAULT_EXCLUDED_DIR_GLOBS
    secret_file_patterns: tuple[str, ...] = DEFAULT_SECRET_FILE_PATTERNS
    binary_extensions: frozenset[str] = DEFAULT_BINARY_EXTENSIONS
    supported_extensions: frozenset[str] = SUPPORTED_TEXT_EXTENSIONS
    extra_excluded_patterns: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if self.workspace_root is not None:
            self.workspace_root = Path(self.workspace_root).expanduser().resolve()

    def validate_folder_for_authorization(self, folder_path: str | Path) -> Path:
        """Validate that a folder exists, is a directory, and is within workspace_root (if set)."""
        resolved = Path(folder_path).expanduser().resolve()
        if not resolved.exists() or not resolved.is_dir():
            raise UnauthorizedPathError(f"Folder does not exist or is not a directory: {resolved}")
        if resolved == Path("/"):
            raise UnauthorizedPathError("Refusing to authorize filesystem root '/'.")
        if resolved == Path.home().resolve() and self.workspace_root is None:
            raise UnauthorizedPathError(
                "Refusing to authorize entire home directory by default. Authorize a specific project folder."
            )
        if self.workspace_root is not None:
            try:
                resolved.relative_to(self.workspace_root)
            except ValueError as exc:
                raise UnauthorizedPathError(
                    f"Folder {resolved} is outside the configured workspace root {self.workspace_root}."
                ) from exc
        return resolved

    def is_dir_excluded(self, dir_path: Path) -> bool:
        """Return True if a directory should be skipped during traversal."""
        name = dir_path.name
        if name in self.excluded_dirs:
            return True
        lower_name = name.lower()
        for pattern in self.excluded_dir_globs + self.extra_excluded_patterns:
            if fnmatch.fnmatch(lower_name, pattern.lower()):
                return True
        return False

    def exclusion_reason(
        self,
        file_path: Path,
        check_content: bool = True,
        root: Path | None = None,
    ) -> str | None:
        """Return a reason string if the file must be excluded, or None if allowed."""
        name = file_path.name
        lower_name = name.lower()
        ext = file_path.suffix.lower()

        # Scope directory exclusion checks to segments inside the authorized root when provided
        if root is not None:
            try:
                parent_parts = file_path.relative_to(root).parts[:-1]
            except ValueError:
                parent_parts = file_path.parent.parts
        else:
            parent_parts = file_path.parent.parts

        for part in parent_parts:
            if part in self.excluded_dirs:
                return f"inside excluded directory '{part}'"
            lower_part = part.lower()
            for pattern in self.excluded_dir_globs:
                if fnmatch.fnmatch(lower_part, pattern.lower()):
                    return f"inside excluded directory matching '{pattern}'"

        # Secret file checks (allow explicit non-secret templates like .env.example)
        if lower_name not in ALLOWED_TEMPLATE_FILENAMES:
            for pattern in self.secret_file_patterns:
                if fnmatch.fnmatch(lower_name, pattern.lower()):
                    return f"matches secret/credential pattern '{pattern}'"

        for pattern in self.extra_excluded_patterns:
            if fnmatch.fnmatch(lower_name, pattern.lower()):
                return f"matches custom exclusion pattern '{pattern}'"

        # Binary extension check
        if ext in self.binary_extensions:
            return f"binary extension '{ext}'"

        # Extension allowlist check (explicitly allowed template files bypass extension check)
        if lower_name not in ALLOWED_TEMPLATE_FILENAMES:
            if ext:
                if ext not in self.supported_extensions:
                    return f"unsupported file extension '{ext}'"
            else:
                if name not in SUPPORTED_EXTENSIONLESS_FILENAMES:
                    return "unsupported extensionless file"

        try:
            stat = file_path.stat()
        except OSError as exc:
            return f"unreadable file: {exc}"

        if stat.st_size > self.max_file_size_bytes:
            return f"file exceeds size limit ({stat.st_size} > {self.max_file_size_bytes} bytes)"

        # Office/PDF containers are binary archives on disk; skip raw null-byte check for them
        if check_content and ext not in {".docx", ".odt", ".pdf"}:
            if is_likely_binary(file_path):
                return "detected binary content"

        return None

    def check_file_allowed(
        self,
        file_path: str | Path,
        authorized_roots: Iterable[Path],
        check_content: bool = True,
    ) -> tuple[Path, Path]:
        """Verify file is inside an authorized folder and not excluded.

        Returns `(resolved_file_path, matching_authorized_root)`.
        """
        resolved = Path(file_path).expanduser().resolve()
        matched_root: Path | None = None
        for root in authorized_roots:
            resolved_root = Path(root).expanduser().resolve()
            try:
                resolved.relative_to(resolved_root)
                matched_root = resolved_root
                break
            except ValueError:
                continue

        if matched_root is None:
            raise UnauthorizedPathError(
                f"File '{resolved}' is not inside any explicitly authorized folder."
            )

        reason = self.exclusion_reason(resolved, check_content=check_content, root=matched_root)
        if reason is not None:
            raise ExcludedFileError(f"File '{resolved}' is excluded by policy: {reason}.")

        return resolved, matched_root


class ExternalUploadGuard:
    """Blocks sending local file contents to external AI providers without explicit user approval."""

    def __init__(self, db: DoryDatabase) -> None:
        self._db = db

    def approve_upload(
        self,
        file_path: str | Path,
        file_sha256: str,
        provider: str,
        note: str = "",
    ) -> dict:
        """Record explicit user approval for uploading a specific file version to a provider."""
        resolved = str(Path(file_path).expanduser().resolve())
        provider_clean = provider.strip().lower()
        if not provider_clean:
            raise ValueError("provider must be a non-empty string")
        now = utc_now_iso()
        with self._db.transaction() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO external_upload_approvals
                    (file_path, file_sha256, provider, approved_at, note)
                VALUES (?, ?, ?, ?, ?)
                """,
                (resolved, file_sha256, provider_clean, now, note),
            )
        return {
            "file_path": resolved,
            "file_sha256": file_sha256,
            "provider": provider_clean,
            "approved_at": now,
            "note": note,
        }

    def revoke_approval(
        self,
        file_path: str | Path,
        provider: str | None = None,
    ) -> int:
        """Revoke recorded external upload approvals for a file (optionally scoped to one provider)."""
        resolved = str(Path(file_path).expanduser().resolve())
        with self._db.transaction() as conn:
            if provider:
                cur = conn.execute(
                    "DELETE FROM external_upload_approvals WHERE file_path = ? AND provider = ?",
                    (resolved, provider.strip().lower()),
                )
            else:
                cur = conn.execute(
                    "DELETE FROM external_upload_approvals WHERE file_path = ?",
                    (resolved,),
                )
            return cur.rowcount

    def is_approved(self, file_path: str | Path, file_sha256: str, provider: str) -> bool:
        """Return True only if the exact file hash was approved for the given provider."""
        resolved = str(Path(file_path).expanduser().resolve())
        row = self._db.query_one(
            """
            SELECT 1 FROM external_upload_approvals
            WHERE file_path = ? AND file_sha256 = ? AND provider = ?
            """,
            (resolved, file_sha256, provider.strip().lower()),
        )
        return row is not None

    def require_approval(self, file_path: str | Path, file_sha256: str, provider: str) -> None:
        """Raise ExternalUploadNotApprovedError unless the user approved this exact file version."""
        if not self.is_approved(file_path, file_sha256, provider):
            raise ExternalUploadNotApprovedError(
                f"Uploading '{file_path}' to external provider '{provider}' requires explicit user approval."
            )

    def list_approvals(self) -> list[dict]:
        rows = self._db.query_all(
            """
            SELECT file_path, file_sha256, provider, approved_at, note
            FROM external_upload_approvals
            ORDER BY approved_at DESC
            """
        )
        return [dict(r) for r in rows]
