"""Unit tests for Dory's local persistent conversation memory and user-controlled notes."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from dory.core import DoryKnowledgeService


class TestPersistentMemory(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "dory_memory_test.db"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_conversations_and_messages_persist_across_restarts(self) -> None:
        with DoryKnowledgeService(db_path=self.db_path) as svc:
            conv = svc.create_conversation(title="Linux Mint Setup", metadata={"platform": "linux-mint"})
            m1 = svc.add_message(conv.id, "user", "How does Dory index local project files?")
            m2 = svc.add_message(
                conv.id,
                "assistant",
                "Dory uses SQLite FTS5 over explicitly authorized folders.",
                provider="local",
                model="dory-core",
                sources=[{"rel_path": "dory/files/indexer.py", "start_line": 1, "end_line": 20}],
            )
            self.assertEqual(m1.role, "user")
            self.assertEqual(len(m2.sources), 1)
            conv_id = conv.id

        # Reopen fresh database instance to confirm persistence
        with DoryKnowledgeService(db_path=self.db_path) as svc2:
            convs = svc2.list_conversations()
            self.assertEqual(len(convs), 1)
            self.assertEqual(convs[0].id, conv_id)
            msgs = svc2.get_messages(conv_id)
            self.assertEqual(len(msgs), 2)
            self.assertEqual(msgs[1].sources[0]["rel_path"], "dory/files/indexer.py")

            hits = svc2.search_memory("SQLite FTS5 authorized")
            self.assertTrue(any(h.entity_type == "message" and h.conversation_id == conv_id for h in hits))

            # User-controlled deletion
            self.assertTrue(svc2.delete_conversation(conv_id))
            self.assertEqual(svc2.list_conversations(), [])
            self.assertEqual(svc2.search_memory("SQLite FTS5 authorized"), [])

    def test_user_controlled_notes_crud_and_search(self) -> None:
        with DoryKnowledgeService(db_path=self.db_path) as svc:
            note = svc.save_memory_note(
                content="User runs Linux Mint on their development laptop.",
                category="environment",
                key="os_platform",
            )
            # Updating by key overwrites in-place rather than duplicating
            updated = svc.save_memory_note(
                content="User runs Linux Mint Cinnamon with Python 3.11.",
                category="environment",
                key="os_platform",
            )
            self.assertEqual(note.id, updated.id)
            self.assertEqual(len(svc.list_memory_notes(category="environment")), 1)

            hits = svc.search_memory("Cinnamon Python")
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0].entity_type, "note")
            self.assertEqual(hits[0].entity_id, note.id)

            # Export and delete
            exported = svc.export_memory()
            self.assertEqual(len(exported["notes"]), 1)
            self.assertTrue(svc.delete_memory_note(note.id))
            self.assertEqual(svc.list_memory_notes(), [])
            self.assertEqual(svc.search_memory("Cinnamon Python"), [])

    def test_legacy_memory_json_import_deduplicates_system_prompts(self) -> None:
        legacy_file = self.root / "memory.json"
        legacy_data = [
            {"role": "system", "content": "You are Dory..."},
            {"role": "system", "content": "You are Dory..."},
            {"role": "user", "content": "Hello Dory"},
            {"role": "assistant", "content": "Hi! Ready to help with Linux."},
        ]
        legacy_file.write_text(json.dumps(legacy_data), encoding="utf-8")

        with DoryKnowledgeService(db_path=self.db_path) as svc:
            conv = svc.import_legacy_memory(legacy_file)
            self.assertIsNotNone(conv)
            msgs = svc.get_messages(conv.id)
            self.assertEqual(len(msgs), 2)
            self.assertEqual([m.role for m in msgs], ["user", "assistant"])
            # Original legacy file remains untouched
            self.assertTrue(legacy_file.exists())


if __name__ == "__main__":
    unittest.main()
