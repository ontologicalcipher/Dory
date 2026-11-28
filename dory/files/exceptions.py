"""Custom exceptions for Dory's file intelligence and security controls."""

from __future__ import annotations


class DoryFileError(Exception):
    """Base exception for file intelligence operations."""


class UnauthorizedPathError(DoryFileError):
    """Raised when accessing a file or folder outside explicitly authorized folders."""


class ExcludedFileError(DoryFileError):
    """Raised when attempting to read or index a secret, binary, or excluded file."""


class UnsupportedFileError(DoryFileError):
    """Raised when a file format cannot be decoded as text or a supported document."""


class ExternalUploadNotApprovedError(DoryFileError):
    """Raised when code attempts to send local file content to an external provider without user approval."""
