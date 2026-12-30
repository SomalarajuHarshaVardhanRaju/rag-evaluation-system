"""
Module 29: Multi-Format RAG Data Ingestion Platform.

Supports: PDF, DOCX (stdlib zipfile/XML), TXT, Markdown, CSV, and HTML (stdlib html.parser).
Features:
- Parsing, cleaning & metadata extraction
- Recursive and semantic chunking strategies
- Document versioning, SHA-256 duplicate detection & incremental ingestion
- Ingestion job tracking (SQLite), failed ingestion retries & batch ingestion
- Document deletion and re-indexing
"""

from __future__ import annotations

import csv
import hashlib
import io
import logging
import re
import sqlite3
import zipfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable, Dict, List, Literal, Optional, Sequence
from xml.etree import ElementTree as ET

from langchain_core.documents import Document

from src.chunking import generate_chunk_id, normalize_text, split_documents

logger = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = frozenset({".pdf", ".docx", ".txt", ".md", ".markdown", ".csv", ".html", ".htm"})
ChunkStrategy = Literal["recursive", "semantic"]


class _HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip = False
        self.parts: List[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag.lower() in ("script", "style", "noscript"):
            self._skip = True

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in ("script", "style", "noscript"):
            self._skip = False
        elif tag.lower() in ("p", "div", "br", "li", "h1", "h2", "h3", "tr"):
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip and data.strip():
            self.parts.append(data.strip())


def parse_docx_text(path: Path) -> str:
    """Extract text from a DOCX file using only the Python standard library."""
    with zipfile.ZipFile(str(path), "r") as zf:
        xml_bytes = zf.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    paragraphs: List[str] = []
    for para in root.iter():
        if para.tag.endswith("}p"):
            texts = [el.text for el in para.iter() if el.tag.endswith("}t") and el.text]
            if texts:
                paragraphs.append("".join(texts))
    return "\n".join(paragraphs)


def parse_html_text(raw_html: str) -> str:
    parser = _HTMLTextExtractor()
    parser.feed(raw_html)
    return "\n".join(part for part in parser.parts if part)


def parse_document_file(file_path: str | Path) -> List[Document]:
    """Parse any supported document format into cleaned LangChain Documents."""
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"Document not found: {path}")

    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Unsupported format '{suffix}'. Supported: {sorted(SUPPORTED_EXTENSIONS)}")

    docs: List[Document] = []
    if suffix == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        for page_idx, page in enumerate(reader.pages):
            text = normalize_text(page.extract_text() or "")
            if text:
                docs.append(
                    Document(
                        page_content=text,
                        metadata={"source": str(path), "source_file": path.name, "page": page_idx, "format": "pdf"},
                    )
                )
    elif suffix == ".docx":
        text = normalize_text(parse_docx_text(path))
        if text:
            docs.append(Document(page_content=text, metadata={"source": str(path), "source_file": path.name, "page": 0, "format": "docx"}))
    elif suffix == ".csv":
        raw = path.read_text(encoding="utf-8-sig")
        reader = csv.DictReader(io.StringIO(raw))
        rows = [", ".join(f"{k}: {v}" for k, v in row.items() if v) for row in reader]
        text = normalize_text("\n".join(rows))
        if text:
            docs.append(Document(page_content=text, metadata={"source": str(path), "source_file": path.name, "page": 0, "format": "csv"}))
    elif suffix in (".html", ".htm"):
        raw = path.read_text(encoding="utf-8", errors="ignore")
        text = normalize_text(parse_html_text(raw))
        if text:
            docs.append(Document(page_content=text, metadata={"source": str(path), "source_file": path.name, "page": 0, "format": "html"}))
    else:
        fmt = "markdown" if suffix in (".md", ".markdown") else "txt"
        raw = path.read_text(encoding="utf-8", errors="ignore")
        text = normalize_text(raw)
        if text:
            docs.append(Document(page_content=text, metadata={"source": str(path), "source_file": path.name, "page": 0, "format": fmt}))

    if not docs:
        raise ValueError(f"No readable text extracted from {path}")
    return docs


def semantic_chunk_documents(
    documents: Sequence[Document],
    max_chunk_chars: int = 800,
) -> List[Document]:
    """Group coherent sentences/paragraphs up to `max_chunk_chars` respecting topic breaks."""
    chunks: List[Document] = []
    idx = 0
    for doc in documents:
        paragraphs = [p.strip() for p in re.split(r"\n{2,}", doc.page_content) if p.strip()]
        buffer: List[str] = []
        buf_len = 0
        for para in paragraphs:
            if buffer and buf_len + len(para) > max_chunk_chars:
                meta = {**(doc.metadata or {}), "chunk_index": idx, "chunk_strategy": "semantic"}
                chunk = Document(page_content="\n\n".join(buffer), metadata=meta)
                chunk.metadata["chunk_id"] = generate_chunk_id(chunk)
                chunks.append(chunk)
                idx += 1
                buffer = [para]
                buf_len = len(para)
            else:
                buffer.append(para)
                buf_len += len(para) + 2
        if buffer:
            meta = {**(doc.metadata or {}), "chunk_index": idx, "chunk_strategy": "semantic"}
            chunk = Document(page_content="\n\n".join(buffer), metadata=meta)
            chunk.metadata["chunk_id"] = generate_chunk_id(chunk)
            chunks.append(chunk)
            idx += 1
    return chunks


class IngestionRegistry:
    """SQLite-backed document registry supporting versioning, dedup & job tracking."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    doc_id TEXT PRIMARY KEY,
                    source_file TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    chunk_count INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    error_message TEXT,
                    updated_at_utc TEXT NOT NULL
                );
                """
            )

    @staticmethod
    def _file_sha256(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def ingest_file(
        self,
        file_path: str | Path,
        *,
        strategy: ChunkStrategy = "recursive",
        index_fn: Optional[Callable[[List[Document]], Any]] = None,
        max_retries: int = 2,
    ) -> Dict[str, Any]:
        path = Path(file_path)
        doc_id = path.name.lower()
        content_hash = self._file_sha256(path)
        now = datetime.now(timezone.utc).isoformat()

        with self._connect() as conn:
            existing = conn.execute(
                "SELECT content_hash, version, chunk_count FROM documents WHERE doc_id = ?",
                (doc_id,),
            ).fetchone()

        if existing and existing["content_hash"] == content_hash:
            return {
                "doc_id": doc_id,
                "status": "SKIPPED_DUPLICATE",
                "version": int(existing["version"]),
                "chunk_count": int(existing["chunk_count"]),
            }

        version = int(existing["version"]) + 1 if existing else 1
        last_error: Optional[Exception] = None
        for attempt in range(1, max_retries + 2):
            try:
                raw_docs = parse_document_file(path)
                chunks = (
                    semantic_chunk_documents(raw_docs)
                    if strategy == "semantic"
                    else split_documents(raw_docs)
                )
                for chunk in chunks:
                    chunk.metadata["version"] = version
                if index_fn is not None:
                    index_fn(chunks)
                with self._connect() as conn:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO documents (
                            doc_id, source_file, content_hash, version, chunk_count,
                            status, error_message, updated_at_utc
                        ) VALUES (?, ?, ?, ?, ?, 'INDEXED', NULL, ?)
                        """,
                        (doc_id, path.name, content_hash, version, len(chunks), now),
                    )
                return {
                    "doc_id": doc_id,
                    "status": "INDEXED",
                    "version": version,
                    "chunk_count": len(chunks),
                    "attempts": attempt,
                }
            except Exception as exc:
                last_error = exc

        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO documents (
                    doc_id, source_file, content_hash, version, chunk_count,
                    status, error_message, updated_at_utc
                ) VALUES (?, ?, ?, ?, 0, 'FAILED', ?, ?)
                """,
                (doc_id, path.name, content_hash, version, str(last_error)[:300], now),
            )
        return {"doc_id": doc_id, "status": "FAILED", "error": str(last_error)}

    def ingest_batch(
        self,
        paths: Sequence[str | Path],
        *,
        strategy: ChunkStrategy = "recursive",
        index_fn: Optional[Callable[[List[Document]], Any]] = None,
    ) -> List[Dict[str, Any]]:
        return [self.ingest_file(p, strategy=strategy, index_fn=index_fn) for p in paths]

    def list_documents(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM documents ORDER BY updated_at_utc DESC").fetchall()
        return [dict(r) for r in rows]

    def delete_document(
        self,
        doc_id: str,
        delete_index_fn: Optional[Callable[[str], Any]] = None,
    ) -> bool:
        key = doc_id.lower()
        if delete_index_fn is not None:
            delete_index_fn(key)
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM documents WHERE doc_id = ?", (key,))
        return cur.rowcount > 0
