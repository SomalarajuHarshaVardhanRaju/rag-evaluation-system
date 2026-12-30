"""
Module 16 (Phase 1): Persistent ChromaDB Vector Store with SHA-256 Deduplication.

Features:
- Deterministic SHA-256 chunk IDs to prevent duplicate entries across re-ingestion.
- Safe timestamped directory backups before deduplication or migration.
- Collection-scoped deduplication and targeted source migration so unrelated
  documents and collections are never deleted.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from langchain_chroma import Chroma
from langchain_core.documents import Document

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

if __package__:
    from .chunking import generate_chunk_id
    from .embeddings import get_embedding_model
else:
    from chunking import generate_chunk_id
    from embeddings import get_embedding_model

logger = logging.getLogger(__name__)

CHROMA_PATH = os.getenv("CHROMA_PATH", str(PROJECT_ROOT / "data" / "chroma_db"))
COLLECTION_NAME = os.getenv("CHROMA_COLLECTION_NAME", "employee_handbook")


def _resolve_chroma_path(persist_directory: Optional[str | Path] = None) -> Path:
    return Path(persist_directory) if persist_directory else Path(CHROMA_PATH)


def backup_vector_store(
    persist_directory: Optional[str | Path] = None,
    backup_root: Optional[str | Path] = None,
) -> Path:
    """Create a timestamped filesystem backup of the persistent ChromaDB directory."""
    source_dir = _resolve_chroma_path(persist_directory)
    if not source_dir.exists():
        raise FileNotFoundError(f"ChromaDB directory not found for backup: {source_dir}")

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    target_root = Path(backup_root) if backup_root else source_dir.parent
    backup_path = target_root / f"{source_dir.name}_backup_{timestamp}"

    shutil.copytree(source_dir, backup_path)
    logger.info("Created ChromaDB backup at %s", backup_path)
    return backup_path


def _content_fingerprint(content: str, metadata: Optional[dict]) -> str:
    """Compute a normalized content fingerprint for deduplicating legacy entries."""
    meta = metadata or {}
    source_file = os.path.basename(str(meta.get("source", "unknown"))).lower()
    try:
        page = int(meta.get("page", 0))
    except (TypeError, ValueError):
        page = 0
    normalized = re.sub(r"\s+", " ", (content or "").strip())
    return f"{source_file}|{page}|{normalized}"


def load_vector_store(
    collection_name: str = COLLECTION_NAME,
    persist_directory: Optional[str | Path] = None,
) -> Chroma:
    """Load an existing ChromaDB collection using the configured Gemini embeddings."""
    db_path = _resolve_chroma_path(persist_directory)
    if not db_path.exists():
        raise FileNotFoundError(f"ChromaDB storage not found at: {db_path}")

    embedding_model = get_embedding_model()
    return Chroma(
        collection_name=collection_name,
        embedding_function=embedding_model,
        persist_directory=str(db_path),
    )


def add_documents_to_vector_store(
    chunks: List[Document],
    collection_name: str = COLLECTION_NAME,
    persist_directory: Optional[str | Path] = None,
) -> Tuple[Chroma, int, int]:
    """
    Safely add chunks to ChromaDB using deterministic SHA-256 IDs.

    Skips any chunk whose ID or normalized content already exists in the
    collection, ensuring repeated ingestion never creates duplicates.

    Returns:
        Tuple of (vector_store, added_count, skipped_count).
    """
    if not chunks:
        raise ValueError("No document chunks provided.")

    db_path = _resolve_chroma_path(persist_directory)
    db_path.mkdir(parents=True, exist_ok=True)

    embedding_model = get_embedding_model()
    vector_store = Chroma(
        collection_name=collection_name,
        embedding_function=embedding_model,
        persist_directory=str(db_path),
    )

    existing = vector_store.get(include=["documents", "metadatas"])
    existing_ids = set(existing.get("ids") or [])
    existing_fingerprints = {
        _content_fingerprint(doc_text, meta)
        for doc_text, meta in zip(
            existing.get("documents") or [],
            existing.get("metadatas") or [],
        )
    }

    new_chunks: List[Document] = []
    new_ids: List[str] = []
    skipped = 0

    for chunk in chunks:
        chunk_id = chunk.metadata.get("chunk_id") or generate_chunk_id(chunk)
        chunk.metadata["chunk_id"] = chunk_id
        fingerprint = _content_fingerprint(chunk.page_content, chunk.metadata)

        if chunk_id in existing_ids or fingerprint in existing_fingerprints:
            skipped += 1
            continue

        existing_ids.add(chunk_id)
        existing_fingerprints.add(fingerprint)
        new_chunks.append(chunk)
        new_ids.append(chunk_id)

    if new_chunks:
        vector_store.add_documents(documents=new_chunks, ids=new_ids)
        logger.info(
            "Added %d new chunk(s) to '%s' (skipped %d duplicate(s)).",
            len(new_chunks),
            collection_name,
            skipped,
        )
    else:
        logger.info(
            "No new chunks added to '%s' (all %d chunk(s) already exist).",
            collection_name,
            skipped,
        )

    return vector_store, len(new_chunks), skipped


def create_vector_store(
    chunks: List[Document],
    collection_name: str = COLLECTION_NAME,
    persist_directory: Optional[str | Path] = None,
) -> Chroma:
    """
    Create or safely append to a ChromaDB collection without duplicates.

    Preserves the original public signature of Module 4 while using deterministic
    SHA-256 IDs for idempotent ingestion.
    """
    vector_store, added_count, skipped_count = add_documents_to_vector_store(
        chunks=chunks,
        collection_name=collection_name,
        persist_directory=persist_directory,
    )
    print(
        f"Successfully stored {added_count} unique chunk(s) "
        f"(skipped {skipped_count} duplicate(s))."
    )
    return vector_store


def deduplicate_vector_store(
    collection_name: str = COLLECTION_NAME,
    persist_directory: Optional[str | Path] = None,
    create_backup: bool = True,
) -> Dict[str, object]:
    """
    Safely remove duplicate entries from a single ChromaDB collection.

    Unrelated documents and other collections are preserved untouched.
    """
    db_path = _resolve_chroma_path(persist_directory)
    backup_path: Optional[Path] = None
    if create_backup:
        backup_path = backup_vector_store(db_path)

    vector_store = load_vector_store(
        collection_name=collection_name,
        persist_directory=db_path,
    )
    existing = vector_store.get(include=["documents", "metadatas"])
    ids = existing.get("ids") or []
    docs = existing.get("documents") or []
    metadatas = existing.get("metadatas") or []

    seen_fingerprints = set()
    duplicate_ids: List[str] = []

    for doc_id, doc_text, meta in zip(ids, docs, metadatas):
        fp = _content_fingerprint(doc_text, meta)
        if fp in seen_fingerprints:
            duplicate_ids.append(doc_id)
        else:
            seen_fingerprints.add(fp)

    if duplicate_ids:
        vector_store.delete(ids=duplicate_ids)
        logger.info(
            "Deleted %d duplicate chunk(s) from '%s'. Unique count: %d -> %d",
            len(duplicate_ids),
            collection_name,
            len(ids),
            len(ids) - len(duplicate_ids),
        )
    else:
        logger.info(
            "No duplicates found in '%s' (total count: %d).",
            collection_name,
            len(ids),
        )

    return {
        "collection_name": collection_name,
        "backup_path": str(backup_path) if backup_path else None,
        "before_count": len(ids),
        "duplicates_removed": len(duplicate_ids),
        "after_count": len(ids) - len(duplicate_ids),
    }


def migrate_source_chunks(
    source_file: str,
    new_chunks: List[Document],
    collection_name: str = COLLECTION_NAME,
    persist_directory: Optional[str | Path] = None,
    create_backup: bool = True,
) -> Dict[str, object]:
    """
    Safely replace chunks belonging ONLY to `source_file` inside `collection_name`.

    Used to upgrade an existing indexed PDF (such as sample_employee_handbook.pdf)
    to section-aware, glyph-normalized chunks without deleting any unrelated
    documents or other collections.
    """
    if not new_chunks:
        raise ValueError("new_chunks cannot be empty.")

    db_path = _resolve_chroma_path(persist_directory)
    backup_path: Optional[Path] = None
    if create_backup and db_path.exists():
        backup_path = backup_vector_store(db_path)

    target_basename = os.path.basename(source_file).lower()

    vector_store = load_vector_store(
        collection_name=collection_name,
        persist_directory=db_path,
    )
    existing = vector_store.get(include=["documents", "metadatas"])
    ids = existing.get("ids") or []
    metadatas = existing.get("metadatas") or []

    ids_to_remove = [
        doc_id
        for doc_id, meta in zip(ids, metadatas)
        if os.path.basename(str((meta or {}).get("source", ""))).lower() == target_basename
    ]
    unrelated_count = len(ids) - len(ids_to_remove)

    if ids_to_remove:
        vector_store.delete(ids=ids_to_remove)
        logger.info(
            "Removed %d old chunk(s) for '%s' (preserved %d unrelated chunk(s)).",
            len(ids_to_remove),
            target_basename,
            unrelated_count,
        )

    _, added_count, skipped_count = add_documents_to_vector_store(
        chunks=new_chunks,
        collection_name=collection_name,
        persist_directory=db_path,
    )

    final_count = len(vector_store.get().get("ids") or [])
    logger.info(
        "Migration complete for '%s' in '%s': %d -> %d chunks (added=%d, skipped=%d, unrelated_preserved=%d).",
        target_basename,
        collection_name,
        len(ids),
        final_count,
        added_count,
        skipped_count,
        unrelated_count,
    )

    return {
        "collection_name": collection_name,
        "source_file": target_basename,
        "backup_path": str(backup_path) if backup_path else None,
        "before_count": len(ids),
        "removed_old_source_chunks": len(ids_to_remove),
        "unrelated_preserved": unrelated_count,
        "added_count": added_count,
        "skipped_count": skipped_count,
        "after_count": final_count,
    }


def get_collection_stats(
    collection_name: str = COLLECTION_NAME,
    persist_directory: Optional[str | Path] = None,
) -> Dict[str, object]:
    """Return total and unique chunk counts for inspection and validation."""
    vector_store = load_vector_store(
        collection_name=collection_name,
        persist_directory=persist_directory,
    )
    existing = vector_store.get(include=["documents", "metadatas"])
    ids = existing.get("ids") or []
    docs = existing.get("documents") or []
    metadatas = existing.get("metadatas") or []

    unique_fingerprints = {
        _content_fingerprint(doc_text, meta)
        for doc_text, meta in zip(docs, metadatas)
    }
    sources = sorted(
        {
            os.path.basename(str((meta or {}).get("source", "unknown")))
            for meta in metadatas
        }
    )

    return {
        "collection_name": collection_name,
        "total_chunks": len(ids),
        "unique_chunks": len(unique_fingerprints),
        "duplicate_chunks": len(ids) - len(unique_fingerprints),
        "sources": sources,
    }


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    )

    if __package__:
        from .chunking import split_documents
        from .ingestion import load_pdf
    else:
        from chunking import split_documents
        from ingestion import load_pdf

    pdf_path = str(PROJECT_ROOT / "data" / "documents" / "sample_employee_handbook.pdf")
    documents = load_pdf(pdf_path)
    chunks = split_documents(documents)

    migration_result = migrate_source_chunks(
        source_file=pdf_path,
        new_chunks=chunks,
        collection_name=COLLECTION_NAME,
        create_backup=True,
    )
    print("\nMigration Summary:")
    for key, value in migration_result.items():
        print(f"  {key}: {value}")

    stats = get_collection_stats(COLLECTION_NAME)
    print("\nCollection Validation Stats:")
    for key, value in stats.items():
        print(f"  {key}: {value}")
