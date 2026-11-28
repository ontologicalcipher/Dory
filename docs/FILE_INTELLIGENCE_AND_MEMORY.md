# Dory Local File Intelligence & Memory Subsystem

This document describes the local file intelligence and persistent memory subsystem implemented on branch `feat/file-intelligence-memory`.

## Goals & Safety Invariants

- **Zero default scanning**: Dory never scans the entire laptop or `$HOME` by default. Every folder must be explicitly authorized via `authorize_folder()`.
- **Workspace boundary enforcement**: When `workspace_root` is configured, only directories inside that workspace can be authorized. Filesystem root `/` and bare `$HOME` are rejected by default.
- **Default exclusions**: Secret/credential files (`.env`, `.env.*`, `*.pem`, `*.key`, `credentials.json`, `secrets.*`, SSH keys, etc., while permitting `.env.example`), dependency directories (`node_modules`, `.venv`, `venv`, `vendor`), build/cache outputs (`build`, `dist`, `__pycache__`, `.git`, `checkpoints`), and binary files (by extension and null-byte content sniffing) are excluded by default.
- **External upload approval gate**: Local file contents are marked `local_only=True` and cannot be passed to external AI providers via `prepare_file_for_external_provider()` unless the user explicitly approves that exact file version (pinned by SHA-256 hash) for that specific provider.
- **Zero mandatory third-party dependencies**: Built entirely on the Python 3.11+ standard library (`sqlite3` with FTS5, `pathlib`, `hashlib`, `zipfile`, `xml.etree.ElementTree`). Optional `pypdf` support is used if installed for `.pdf` files.

## Module Layout

| File | Responsibility |
| :--- | :--- |
| `dory/storage/sqlite_store.py` | Thread-safe local SQLite database (`WAL` mode, foreign keys, schema versioning) storing `authorized_folders`, `indexed_files`, `file_contents_fts`, `conversations`, `messages`, `memory_notes`, `memory_fts`, and `external_upload_approvals`. Default path: `~/.local/share/dory/dory.db` (override via `DORY_DB_PATH`). |
| `dory/files/exceptions.py` | Typed exceptions: `UnauthorizedPathError`, `ExcludedFileError`, `UnsupportedFileError`, `ExternalUploadNotApprovedError`. |
| `dory/files/policy.py` | `FilePolicy` (workspace/folder boundaries, secret/dependency/build/binary exclusions, binary sniffing) and `ExternalUploadGuard` (hash-pinned provider upload approvals). |
| `dory/files/reader.py` | `FileReader` for text/code/config files plus stdlib `.docx`/`.odt` and optional `.pdf` extraction, returning `FileContent` with line count and SHA-256 digest. |
| `dory/files/indexer.py` | `FileIndexer` for folder authorization, revocation, incremental `index_all()` / `index_folder()` (using `(size_bytes, mtime_ns)` fast-path + SHA-256 verification + stale-file cleanup), and single-file `reindex_file()`. |
| `dory/files/search.py` | `FileSearchEngine` using SQLite FTS5 (`bm25` ranking) + filename substring search, returning `FileExcerpt` objects with source file paths, line ranges, and `GroundedContext` for Dory Core. |
| `dory/memory/store.py` | `MemoryStore` for persistent conversations, messages (with provider/model/source citations), user-controlled memory notes, FTS5 search, JSON export, deletion, and non-destructive import from legacy `~/dory-ai/memory.json`. |
| `dory/core/knowledge_service.py` | `DoryKnowledgeService` facade and `KnowledgeSubsystemProtocol` defining the clean contract for Dory Core. |

## Dory Core Integration Example

```python
from pathlib import Path
from dory.core import DoryKnowledgeService

with DoryKnowledgeService(workspace_root=Path("~/dory-workspace")) as knowledge:
    # 1. Explicit folder authorization (required before indexing or reading)
    knowledge.authorize_folder("~/dory-workspace/Dory", label="Dory")

    # 2. Incremental indexing (unchanged files are skipped automatically)
    report = knowledge.index_workspace()

    # 3. Search filenames & contents and retrieve grounded excerpts
    context = knowledge.get_grounded_file_context("CausalSelfAttention", limit=5)
    prompt_block = context.format_prompt_context()

    # 4. Persist conversation turns with source citations
    conv = knowledge.create_conversation("Architecture Review")
    knowledge.add_message(
        conv.id,
        role="assistant",
        content="CausalSelfAttention is defined in dory_model.py.",
        sources=[{"rel_path": e.rel_path, "start_line": e.start_line, "end_line": e.end_line} for e in context.excerpts],
    )

    # 5. External AI upload requires explicit user approval per file hash + provider
    knowledge.approve_external_upload("~/dory-workspace/Dory/dory_model.py", provider="gemini")
    approved_content = knowledge.prepare_file_for_external_provider(
        "~/dory-workspace/Dory/dory_model.py", provider="gemini"
    )
```

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```
