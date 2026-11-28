"""Unified interface for Dory Core to call File Intelligence and Persistent Memory."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Protocol

from dory.files import (
    AuthorizedFolder,
    ExternalUploadGuard,
    FileContent,
    FileExcerpt,
    FileIndexer,
    FilePolicy,
    FileReader,
    FileSearchEngine,
    GroundedContext,
    IndexReport,
)
from dory.memory import (
    Conversation,
    MemoryNote,
    MemorySearchHit,
    MemoryStore,
    Message,
)
from dory.storage import DoryDatabase


class KnowledgeSubsystemProtocol(Protocol):
    """Contract that Dory Core depends on for local file intelligence and memory."""

    def authorize_folder(self, folder_path: str | Path, label: str | None = None) -> AuthorizedFolder: ...
    def revoke_folder(self, folder_path: str | Path, remove_index: bool = True) -> bool: ...
    def list_authorized_folders(self) -> list[AuthorizedFolder]: ...
    def index_workspace(self) -> IndexReport: ...
    def reindex_file(self, file_path: str | Path) -> str: ...
    def search_files(
        self,
        query: str,
        mode: str = "all",
        folder_path: str | Path | None = None,
        extensions: Iterable[str] | None = None,
        limit: int = 10,
    ) -> list[FileExcerpt]: ...
    def read_file(self, file_path: str | Path, max_chars: int | None = None) -> FileContent: ...
    def get_grounded_file_context(
        self,
        query: str,
        limit: int = 5,
        folder_path: str | Path | None = None,
        extensions: Iterable[str] | None = None,
    ) -> GroundedContext: ...
    def prepare_file_for_external_provider(
        self,
        file_path: str | Path,
        provider: str,
        max_chars: int | None = None,
    ) -> FileContent: ...


class DoryKnowledgeService:
    """High-level local facade combining File Intelligence, External Upload Guard, and Memory."""

    def __init__(
        self,
        db_path: str | Path | None = None,
        workspace_root: str | Path | None = None,
        policy: FilePolicy | None = None,
    ) -> None:
        self.db = DoryDatabase(db_path=db_path)
        self.policy = policy or FilePolicy(
            workspace_root=Path(workspace_root) if workspace_root is not None else None
        )
        self.reader = FileReader(self.policy)
        self.indexer = FileIndexer(self.db, policy=self.policy, reader=self.reader)
        self.search_engine = FileSearchEngine(self.db, reader=self.reader)
        self.upload_guard = ExternalUploadGuard(self.db)
        self.memory = MemoryStore(self.db)

    # --- Folder Authorization & Indexing ---

    def authorize_folder(self, folder_path: str | Path, label: str | None = None) -> AuthorizedFolder:
        return self.indexer.authorize_folder(folder_path, label=label)

    def revoke_folder(self, folder_path: str | Path, remove_index: bool = True) -> bool:
        return self.indexer.revoke_folder(folder_path, remove_index=remove_index)

    def list_authorized_folders(self) -> list[AuthorizedFolder]:
        return self.indexer.list_authorized_folders()

    def index_workspace(self) -> IndexReport:
        """Incrementally index all explicitly authorized folders (never scans unauthorized paths)."""
        return self.indexer.index_all()

    def index_folder(self, folder_path: str | Path) -> IndexReport:
        return self.indexer.index_folder(folder_path)

    def reindex_file(self, file_path: str | Path) -> str:
        return self.indexer.reindex_file(file_path)

    def list_indexed_files(self, folder_path: str | Path | None = None) -> list[dict]:
        return self.indexer.list_indexed_files(folder_path=folder_path)

    def get_file_metadata(self, file_path: str | Path) -> dict | None:
        return self.indexer.get_file_metadata(file_path)

    # --- Search, Reading & Grounded Excerpts ---

    def search_files(
        self,
        query: str,
        mode: str = "all",
        folder_path: str | Path | None = None,
        extensions: Iterable[str] | None = None,
        limit: int = 10,
    ) -> list[FileExcerpt]:
        return self.search_engine.search(
            query=query,
            mode=mode,
            folder_path=folder_path,
            extensions=extensions,
            limit=limit,
        )

    def read_file(self, file_path: str | Path, max_chars: int | None = None) -> FileContent:
        return self.reader.read_file(
            file_path=file_path,
            authorized_roots=self.indexer.authorized_roots(),
            max_chars=max_chars,
        )

    def get_grounded_file_context(
        self,
        query: str,
        limit: int = 5,
        folder_path: str | Path | None = None,
        extensions: Iterable[str] | None = None,
    ) -> GroundedContext:
        return self.search_engine.build_grounded_context(
            query=query,
            limit=limit,
            folder_path=folder_path,
            extensions=extensions,
        )

    # --- External AI Provider Upload Controls ---

    def approve_external_upload(
        self,
        file_path: str | Path,
        provider: str,
        note: str = "",
    ) -> dict:
        """Explicitly approve sending the current version of a local file to an external provider."""
        fc = self.read_file(file_path)
        return self.upload_guard.approve_upload(
            file_path=fc.path,
            file_sha256=fc.sha256,
            provider=provider,
            note=note,
        )

    def revoke_external_upload(self, file_path: str | Path, provider: str | None = None) -> int:
        return self.upload_guard.revoke_approval(file_path=file_path, provider=provider)

    def prepare_file_for_external_provider(
        self,
        file_path: str | Path,
        provider: str,
        max_chars: int | None = None,
    ) -> FileContent:
        """Return file contents for an external provider ONLY if the user approved this exact file version."""
        fc = self.read_file(file_path, max_chars=max_chars)
        self.upload_guard.require_approval(fc.path, fc.sha256, provider)
        return fc

    # --- Persistent Conversation Memory & Notes ---

    def create_conversation(
        self,
        title: str = "New Conversation",
        metadata: dict[str, Any] | None = None,
    ) -> Conversation:
        return self.memory.create_conversation(title=title, metadata=metadata)

    def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        provider: str | None = None,
        model: str | None = None,
        sources: list[dict[str, Any]] | None = None,
    ) -> Message:
        return self.memory.add_message(
            conversation_id=conversation_id,
            role=role,
            content=content,
            provider=provider,
            model=model,
            sources=sources,
        )

    def get_messages(self, conversation_id: str, limit: int = 100) -> list[Message]:
        return self.memory.get_messages(conversation_id, limit=limit)

    def list_conversations(self, limit: int = 50) -> list[Conversation]:
        return self.memory.list_conversations(limit=limit)

    def delete_conversation(self, conversation_id: str) -> bool:
        return self.memory.delete_conversation(conversation_id)

    def save_memory_note(
        self,
        content: str,
        category: str = "general",
        key: str | None = None,
        source_conversation_id: str | None = None,
    ) -> MemoryNote:
        return self.memory.save_note(
            content=content,
            category=category,
            key=key,
            source_conversation_id=source_conversation_id,
        )

    def list_memory_notes(self, category: str | None = None, limit: int = 100) -> list[MemoryNote]:
        return self.memory.list_notes(category=category, limit=limit)

    def delete_memory_note(self, note_id: int) -> bool:
        return self.memory.delete_note(note_id)

    def search_memory(self, query: str, limit: int = 10) -> list[MemorySearchHit]:
        return self.memory.search_memory(query, limit=limit)

    def import_legacy_memory(self, json_path: str | Path) -> Conversation | None:
        return self.memory.import_legacy_memory_json(json_path)

    def export_memory(self) -> dict[str, Any]:
        return self.memory.export_all()

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "DoryKnowledgeService":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
