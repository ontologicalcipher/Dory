"""Dory Local File Intelligence subsystem."""

from .exceptions import (
    DoryFileError,
    ExcludedFileError,
    ExternalUploadNotApprovedError,
    UnauthorizedPathError,
    UnsupportedFileError,
)
from .indexer import AuthorizedFolder, FileIndexer, IndexReport
from .policy import ExternalUploadGuard, FilePolicy
from .reader import FileContent, FileReader, compute_sha256
from .search import FileExcerpt, FileSearchEngine, GroundedContext

__all__ = [
    "AuthorizedFolder",
    "DoryFileError",
    "ExcludedFileError",
    "ExternalUploadGuard",
    "ExternalUploadNotApprovedError",
    "FileContent",
    "FileExcerpt",
    "FileIndexer",
    "FilePolicy",
    "FileReader",
    "FileSearchEngine",
    "GroundedContext",
    "IndexReport",
    "UnauthorizedPathError",
    "UnsupportedFileError",
    "compute_sha256",
]
