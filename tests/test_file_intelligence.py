"""Unit and integration tests for Dory's local File Intelligence subsystem."""

from __future__ import annotations

import os
import tempfile
import unittest
import zipfile
from pathlib import Path

from dory.core import DoryKnowledgeService
from dory.files import (
    ExcludedFileError,
    ExternalUploadNotApprovedError,
    UnauthorizedPathError,
)


def _create_minimal_docx(path: Path, paragraphs: list[str]) -> None:
    body = "".join(
        f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>" for text in paragraphs
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", xml)


class TestFileIntelligence(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.project = self.workspace / "sample_project"
        self.project.mkdir()
        self.outside = self.root / "outside_folder"
        self.outside.mkdir()
        self.db_path = self.root / "dory_test.db"

        # Populate sample project with allowed + excluded files
        (self.project / "README.md").write_text(
            "# Sample Project\n\nDory indexes local markdown and Python files safely.\n",
            encoding="utf-8",
        )
        (self.project / "app.py").write_text(
            "def compute_orbital_velocity(radius_km: float) -> float:\n"
            "    # Calculate circular orbital speed\n"
            "    return (398600.4418 / radius_km) ** 0.5\n",
            encoding="utf-8",
        )
        (self.project / ".env.example").write_text(
            "GEMINI_API_KEY=replace-me\n", encoding="utf-8"
        )
        _create_minimal_docx(
            self.project / "notes.docx",
            ["Linux Mint desktop architecture notes", "Local SQLite FTS5 storage"],
        )

        # Excluded secrets
        (self.project / ".env").write_text("OPENAI_API_KEY=sk-secret-value\n", encoding="utf-8")
        (self.project / "credentials.json").write_text('{"token":"top-secret"}', encoding="utf-8")
        (self.project / "server.pem").write_text("-----BEGIN PRIVATE KEY-----", encoding="utf-8")

        # Excluded dependency & build folders
        (self.project / "node_modules" / "pkg").mkdir(parents=True)
        (self.project / "node_modules" / "pkg" / "index.js").write_text("module.exports = 1;", encoding="utf-8")
        (self.project / "build").mkdir()
        (self.project / "build" / "output.txt").write_text("compiled artifact", encoding="utf-8")
        (self.project / "__pycache__").mkdir()
        (self.project / "__pycache__" / "app.cpython-311.pyc").write_bytes(b"\x00\x01\x02")

        # Excluded binary files (by extension and by null-byte sniffing)
        (self.project / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
        (self.project / "disguised_binary.txt").write_bytes(b"hello\x00\x00world\x00binary")

        # Unauthorized outside file
        (self.outside / "private_note.txt").write_text("do not scan me", encoding="utf-8")

        self.service = DoryKnowledgeService(
            db_path=self.db_path,
            workspace_root=self.workspace,
        )

    def tearDown(self) -> None:
        self.service.close()
        self.tmp.cleanup()

    def test_zero_scanning_without_explicit_authorization(self) -> None:
        report = self.service.index_workspace()
        self.assertEqual(report.folders_scanned, 0)
        self.assertEqual(report.total_indexed, 0)
        self.assertEqual(self.service.list_indexed_files(), [])

        with self.assertRaises(UnauthorizedPathError):
            self.service.read_file(self.project / "README.md")

    def test_workspace_boundary_and_root_rejection(self) -> None:
        with self.assertRaises(UnauthorizedPathError):
            self.service.authorize_folder(self.outside)
        with self.assertRaises(UnauthorizedPathError):
            self.service.authorize_folder("/")

    def test_default_exclusions_and_supported_formats(self) -> None:
        self.service.authorize_folder(self.project, label="Sample")
        report = self.service.index_workspace()

        indexed_rels = {item["rel_path"] for item in self.service.list_indexed_files()}
        self.assertEqual(indexed_rels, {"README.md", "app.py", ".env.example", "notes.docx"})
        self.assertEqual(report.added, 4)
        self.assertGreaterEqual(report.skipped, 5)

        # Direct reads of excluded secrets and binaries must be blocked
        for blocked in (".env", "credentials.json", "server.pem", "logo.png", "disguised_binary.txt"):
            with self.assertRaises(ExcludedFileError):
                self.service.read_file(self.project / blocked)

        # Direct read inside excluded build/dependency directories must be blocked
        with self.assertRaises(ExcludedFileError):
            self.service.read_file(self.project / "node_modules" / "pkg" / "index.js")
        with self.assertRaises(ExcludedFileError):
            self.service.read_file(self.project / "build" / "output.txt")

        # DOCX reading works using stdlib
        docx_fc = self.service.read_file(self.project / "notes.docx")
        self.assertEqual(docx_fc.format, "docx")
        self.assertIn("Linux Mint desktop architecture notes", docx_fc.content)

    def test_incremental_reindexing_without_full_rebuild(self) -> None:
        self.service.authorize_folder(self.project)
        first = self.service.index_workspace()
        self.assertEqual(first.added, 4)
        self.assertEqual(first.unchanged, 0)

        # Re-running with no changes skips everything
        second = self.service.index_workspace()
        self.assertEqual(second.added, 0)
        self.assertEqual(second.updated, 0)
        self.assertEqual(second.unchanged, 4)

        # Touching mtime without changing content keeps unchanged count
        readme = self.project / "README.md"
        stat = readme.stat()
        os.utime(readme, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
        touch_report = self.service.index_workspace()
        self.assertEqual(touch_report.updated, 0)
        self.assertEqual(touch_report.unchanged, 4)

        # Modifying one file updates only that file
        app_py = self.project / "app.py"
        app_py.write_text(
            app_py.read_text(encoding="utf-8") + "\n# updated comment for incremental test\n",
            encoding="utf-8",
        )
        stat2 = app_py.stat()
        os.utime(app_py, ns=(stat2.st_atime_ns, stat2.st_mtime_ns + 2_000_000_000))
        third = self.service.index_workspace()
        self.assertEqual(third.added, 0)
        self.assertEqual(third.updated, 1)
        self.assertEqual(third.unchanged, 3)

        # Single-file reindex_file() handles update and deletion
        new_file = self.project / "helper.py"
        new_file.write_text("VALUE = 'quantum_flux_42'\n", encoding="utf-8")
        self.assertEqual(self.service.reindex_file(new_file), "added")
        self.assertEqual(self.service.reindex_file(new_file), "unchanged")
        new_file.unlink()
        self.assertEqual(self.service.reindex_file(new_file), "removed")

    def test_filename_content_search_and_grounded_excerpts(self) -> None:
        self.service.authorize_folder(self.project)
        self.service.index_workspace()

        # Filename search
        fn_hits = self.service.search_files("notes.doc", mode="filename")
        self.assertEqual(len(fn_hits), 1)
        self.assertEqual(fn_hits[0].rel_path, "notes.docx")

        # Content search with source path and line-numbered excerpt
        content_hits = self.service.search_files("orbital velocity", mode="content")
        self.assertEqual(len(content_hits), 1)
        hit = content_hits[0]
        self.assertEqual(hit.rel_path, "app.py")
        self.assertTrue(hit.file_path.endswith("app.py"))
        self.assertGreaterEqual(hit.start_line, 1)
        self.assertIn("compute_orbital_velocity", hit.excerpt)

        # Grounded context for Dory Core
        ctx = self.service.get_grounded_file_context("Linux Mint SQLite")
        self.assertTrue(ctx.local_only)
        self.assertEqual(len(ctx.excerpts), 1)
        self.assertEqual(ctx.excerpts[0].rel_path, "notes.docx")
        formatted = ctx.format_prompt_context()
        self.assertIn("[Source: notes.docx", formatted)

    def test_external_upload_requires_explicit_hash_pinned_approval(self) -> None:
        self.service.authorize_folder(self.project)
        app_py = self.project / "app.py"

        # Blocked by default
        with self.assertRaises(ExternalUploadNotApprovedError):
            self.service.prepare_file_for_external_provider(app_py, provider="gemini")

        # Approve for gemini only
        self.service.approve_external_upload(app_py, provider="gemini", note="User clicked Approve")
        approved_fc = self.service.prepare_file_for_external_provider(app_py, provider="gemini")
        self.assertIn("compute_orbital_velocity", approved_fc.content)

        # Still blocked for a different provider
        with self.assertRaises(ExternalUploadNotApprovedError):
            self.service.prepare_file_for_external_provider(app_py, provider="openai")

        # Modifying the file invalidates the hash-pinned approval
        app_py.write_text(app_py.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")
        with self.assertRaises(ExternalUploadNotApprovedError):
            self.service.prepare_file_for_external_provider(app_py, provider="gemini")

    def test_real_dory_repository_indexing_smoke(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        with DoryKnowledgeService(db_path=self.root / "repo_smoke.db", workspace_root=repo_root) as svc:
            svc.authorize_folder(repo_root, label="Dory Repo")
            report = svc.index_workspace()
            self.assertGreater(report.added, 5)
            hits = svc.search_files("CausalSelfAttention", mode="content")
            self.assertTrue(any(h.rel_path == "dory_model.py" for h in hits))
            # Ensure .git contents are never indexed
            all_paths = [item["rel_path"] for item in svc.list_indexed_files()]
            self.assertFalse(any(p.startswith(".git/") or p == ".git" for p in all_paths))


if __name__ == "__main__":
    unittest.main()
