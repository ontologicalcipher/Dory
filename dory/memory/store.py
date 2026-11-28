"""Local SQLite persistent conversation memory and user-controlled notes for Dory."""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dory.storage.sqlite_store import DoryDatabase, utc_now_iso

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")


@dataclass(frozen=True)
class Conversation:
    id: str
    title: str
    created_at: str
    updated_at: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Message:
    id: int
    conversation_id: str
    role: str
    content: str
    provider: str | None
    model: str | None
    sources: list[dict[str, Any]]
    created_at: str


@dataclass(frozen=True)
class MemoryNote:
    id: int
    key: str | None
    category: str
    content: str
    source_conversation_id: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class MemorySearchHit:
    entity_type: str  # "message" or "note"
    entity_id: int
    conversation_id: str | None
    title: str
    excerpt: str
    score: float


def _fts_query(query: str) -> str:
    tokens = [t for t in _TOKEN_RE.findall(query) if t]
    return " AND ".join(f'"{t}"*' for t in tokens)


class MemoryStore:
    """Stores conversations, messages, and user-managed memory notes in local SQLite."""

    def __init__(self, db: DoryDatabase) -> None:
        self._db = db

    # --- Conversations ---

    def create_conversation(
        self,
        title: str = "New Conversation",
        conversation_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Conversation:
        cid = conversation_id or str(uuid.uuid4())
        now = utc_now_iso()
        meta = metadata or {}
        with self._db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO conversations(id, title, created_at, updated_at, metadata_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (cid, title.strip() or "New Conversation", now, now, json.dumps(meta)),
            )
        return Conversation(id=cid, title=title, created_at=now, updated_at=now, metadata=meta)

    def get_conversation(self, conversation_id: str) -> Conversation | None:
        row = self._db.query_one(
            "SELECT id, title, created_at, updated_at, metadata_json FROM conversations WHERE id = ?",
            (conversation_id,),
        )
        if row is None:
            return None
        return Conversation(
            id=row["id"],
            title=row["title"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            metadata=json.loads(row["metadata_json"] or "{}"),
        )

    def list_conversations(self, limit: int = 50) -> list[Conversation]:
        rows = self._db.query_all(
            """
            SELECT id, title, created_at, updated_at, metadata_json
            FROM conversations
            ORDER BY updated_at DESC
            LIMIT ?
            """,
            (limit,),
        )
        return [
            Conversation(
                id=r["id"],
                title=r["title"],
                created_at=r["created_at"],
                updated_at=r["updated_at"],
                metadata=json.loads(r["metadata_json"] or "{}"),
            )
            for r in rows
        ]

    def delete_conversation(self, conversation_id: str) -> bool:
        """Delete a conversation, all its messages, and its FTS entries."""
        with self._db.transaction() as conn:
            conn.execute(
                "DELETE FROM memory_fts WHERE entity_type = 'message' AND conversation_id = ?",
                (conversation_id,),
            )
            cur = conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
            return cur.rowcount > 0

    # --- Messages ---

    def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        provider: str | None = None,
        model: str | None = None,
        sources: list[dict[str, Any]] | None = None,
    ) -> Message:
        now = utc_now_iso()
        sources_list = sources or []
        with self._db.transaction() as conn:
            conv = conn.execute(
                "SELECT title FROM conversations WHERE id = ?",
                (conversation_id,),
            ).fetchone()
            if conv is None:
                raise KeyError(f"Conversation not found: {conversation_id}")

            cur = conn.execute(
                """
                INSERT INTO messages(
                    conversation_id, role, content, provider, model, sources_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    conversation_id,
                    role,
                    content,
                    provider,
                    model,
                    json.dumps(sources_list, ensure_ascii=False),
                    now,
                ),
            )
            msg_id = int(cur.lastrowid)
            conn.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now, conversation_id),
            )
            conn.execute(
                """
                INSERT INTO memory_fts(entity_type, entity_id, conversation_id, title, content)
                VALUES ('message', ?, ?, ?, ?)
                """,
                (msg_id, conversation_id, conv["title"], content),
            )
        return Message(
            id=msg_id,
            conversation_id=conversation_id,
            role=role,
            content=content,
            provider=provider,
            model=model,
            sources=sources_list,
            created_at=now,
        )

    def get_messages(self, conversation_id: str, limit: int = 100) -> list[Message]:
        rows = self._db.query_all(
            """
            SELECT id, conversation_id, role, content, provider, model, sources_json, created_at
            FROM messages
            WHERE conversation_id = ?
            ORDER BY id ASC
            LIMIT ?
            """,
            (conversation_id, limit),
        )
        return [
            Message(
                id=r["id"],
                conversation_id=r["conversation_id"],
                role=r["role"],
                content=r["content"],
                provider=r["provider"],
                model=r["model"],
                sources=json.loads(r["sources_json"] or "[]"),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def delete_message(self, message_id: int) -> bool:
        with self._db.transaction() as conn:
            conn.execute(
                "DELETE FROM memory_fts WHERE entity_type = 'message' AND entity_id = ?",
                (message_id,),
            )
            cur = conn.execute("DELETE FROM messages WHERE id = ?", (message_id,))
            return cur.rowcount > 0

    # --- User-Controlled Memory Notes ---

    def save_note(
        self,
        content: str,
        category: str = "general",
        key: str | None = None,
        source_conversation_id: str | None = None,
    ) -> MemoryNote:
        now = utc_now_iso()
        cat = category.strip() or "general"
        with self._db.transaction() as conn:
            if key is not None:
                existing = conn.execute(
                    "SELECT id, created_at FROM memory_notes WHERE key = ?",
                    (key,),
                ).fetchone()
                if existing is not None:
                    note_id = int(existing["id"])
                    conn.execute(
                        """
                        UPDATE memory_notes
                        SET category = ?, content = ?, source_conversation_id = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (cat, content, source_conversation_id, now, note_id),
                    )
                    conn.execute(
                        "DELETE FROM memory_fts WHERE entity_type = 'note' AND entity_id = ?",
                        (note_id,),
                    )
                    conn.execute(
                        """
                        INSERT INTO memory_fts(entity_type, entity_id, conversation_id, title, content)
                        VALUES ('note', ?, ?, ?, ?)
                        """,
                        (note_id, source_conversation_id or "", f"{cat}:{key}", content),
                    )
                    return MemoryNote(
                        id=note_id,
                        key=key,
                        category=cat,
                        content=content,
                        source_conversation_id=source_conversation_id,
                        created_at=existing["created_at"],
                        updated_at=now,
                    )

            cur = conn.execute(
                """
                INSERT INTO memory_notes(key, category, content, source_conversation_id, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (key, cat, content, source_conversation_id, now, now),
            )
            note_id = int(cur.lastrowid)
            conn.execute(
                """
                INSERT INTO memory_fts(entity_type, entity_id, conversation_id, title, content)
                VALUES ('note', ?, ?, ?, ?)
                """,
                (note_id, source_conversation_id or "", f"{cat}:{key or note_id}", content),
            )
        return MemoryNote(
            id=note_id,
            key=key,
            category=cat,
            content=content,
            source_conversation_id=source_conversation_id,
            created_at=now,
            updated_at=now,
        )

    def list_notes(self, category: str | None = None, limit: int = 100) -> list[MemoryNote]:
        if category:
            rows = self._db.query_all(
                """
                SELECT id, key, category, content, source_conversation_id, created_at, updated_at
                FROM memory_notes
                WHERE category = ?
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (category, limit),
            )
        else:
            rows = self._db.query_all(
                """
                SELECT id, key, category, content, source_conversation_id, created_at, updated_at
                FROM memory_notes
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (limit,),
            )
        return [
            MemoryNote(
                id=r["id"],
                key=r["key"],
                category=r["category"],
                content=r["content"],
                source_conversation_id=r["source_conversation_id"],
                created_at=r["created_at"],
                updated_at=r["updated_at"],
            )
            for r in rows
        ]

    def delete_note(self, note_id: int) -> bool:
        with self._db.transaction() as conn:
            conn.execute(
                "DELETE FROM memory_fts WHERE entity_type = 'note' AND entity_id = ?",
                (note_id,),
            )
            cur = conn.execute("DELETE FROM memory_notes WHERE id = ?", (note_id,))
            return cur.rowcount > 0

    # --- Search, Legacy Import & User Review ---

    def search_memory(self, query: str, limit: int = 10) -> list[MemorySearchHit]:
        fts_q = _fts_query(query)
        if not fts_q or limit <= 0:
            return []
        rows = self._db.query_all(
            """
            SELECT entity_type, entity_id, conversation_id, title,
                   snippet(memory_fts, 4, '', '', '...', 24) AS excerpt,
                   bm25(memory_fts) AS rank
            FROM memory_fts
            WHERE memory_fts MATCH ?
            ORDER BY rank ASC
            LIMIT ?
            """,
            (fts_q, limit),
        )
        return [
            MemorySearchHit(
                entity_type=r["entity_type"],
                entity_id=int(r["entity_id"]),
                conversation_id=r["conversation_id"] or None,
                title=r["title"],
                excerpt=r["excerpt"],
                score=round(max(0.1, 1.0 / (1.0 + abs(float(r["rank"])))), 4),
            )
            for r in rows
        ]

    def import_legacy_memory_json(
        self,
        json_path: str | Path,
        conversation_title: str = "Imported Legacy Dory Memory",
    ) -> Conversation | None:
        """Non-destructively import messages from legacy ~/dory-ai/memory.json, skipping duplicate system prompts."""
        path = Path(json_path).expanduser().resolve()
        if not path.exists():
            return None
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return None

        cleaned_messages = [
            item
            for item in raw
            if isinstance(item, dict)
            and item.get("role") in {"user", "assistant"}
            and str(item.get("content", "")).strip()
        ]
        if not cleaned_messages:
            return None

        conv = self.create_conversation(
            title=conversation_title,
            metadata={"imported_from": str(path)},
        )
        for item in cleaned_messages:
            self.add_message(
                conversation_id=conv.id,
                role=str(item["role"]),
                content=str(item["content"]),
                provider="legacy-json",
            )
        return conv

    def export_all(self) -> dict[str, Any]:
        """Export all stored conversations, messages, and notes for user review or backup."""
        conversations = self.list_conversations(limit=10000)
        return {
            "conversations": [
                {
                    "id": c.id,
                    "title": c.title,
                    "created_at": c.created_at,
                    "updated_at": c.updated_at,
                    "metadata": c.metadata,
                    "messages": [
                        {
                            "id": m.id,
                            "role": m.role,
                            "content": m.content,
                            "provider": m.provider,
                            "model": m.model,
                            "sources": m.sources,
                            "created_at": m.created_at,
                        }
                        for m in self.get_messages(c.id, limit=10000)
                    ],
                }
                for c in conversations
            ],
            "notes": [
                {
                    "id": n.id,
                    "key": n.key,
                    "category": n.category,
                    "content": n.content,
                    "source_conversation_id": n.source_conversation_id,
                    "created_at": n.created_at,
                    "updated_at": n.updated_at,
                }
                for n in self.list_notes(limit=10000)
            ],
        }
