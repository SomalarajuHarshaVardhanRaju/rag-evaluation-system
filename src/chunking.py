"""
Module 16 (Phase 2): Improved Section-Aware Document Chunking.

Features:
- Fixes common PDF glyph extraction issues (e.g., '■1,000' -> '₹1,000').
- Splits documents along section headings before applying recursive character
  splitting so policy sentences and headings stay intact.
- Attaches rich metadata (source, source_file, page, page_number, section,
  chunk_type, chunk_index, chunk_id).
- Generates deterministic SHA-256 chunk IDs to prevent duplicate indexing.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from typing import List, Tuple

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

logger = logging.getLogger(__name__)

DEFAULT_CHUNK_SIZE = 800
DEFAULT_CHUNK_OVERLAP = 120

# Matches numbered headings like "1. Annual Leave Policy" or "12. Expense Rules"
_NUMBERED_HEADING_RE = re.compile(r"^\s*(\d+\.\s+[A-Z][^\n]{2,80})\s*$")

# Matches common standalone headings (e.g., "Practice Questions", "FAQ", "Appendix")
_STANDALONE_HEADING_RE = re.compile(
    r"^\s*(Practice Questions|Frequently Asked Questions|FAQ|Summary|Appendix|Glossary|Conclusion)\s*$",
    re.IGNORECASE,
)

# Matches broken square glyph emitted by some PDF fonts right before numeric values
_BROKEN_RUPEE_GLYPH_RE = re.compile(r"■(?=\s?\d)")


def normalize_text(text: str) -> str:
    """Clean extracted PDF text and restore broken rupee currency glyphs."""
    if not text:
        return ""

    # Replace Windows/old-Mac newlines and fix known glyph artifacts
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _BROKEN_RUPEE_GLYPH_RE.sub("₹", cleaned)

    # Collapse excessive blank lines while preserving paragraph structure
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    # Trim trailing spaces per line
    cleaned = "\n".join(line.rstrip() for line in cleaned.split("\n"))
    return cleaned.strip()


def classify_section_type(section_name: str) -> str:
    """Tag chunks so retrieval/reranking can distinguish policy text from question lists."""
    lowered = section_name.strip().lower()
    if any(
        token in lowered
        for token in ("practice question", "faq", "frequently asked")
    ):
        return "questions"
    if lowered in ("document overview", "overview", "introduction", "header"):
        return "overview"
    return "policy"


def generate_chunk_id(document: Document) -> str:
    """
    Generate a deterministic SHA-256 ID for a document chunk.

    Uses basename(source), page index, section name, and whitespace-normalized
    content so repeated ingestion of the same document always yields the same ID.
    """
    metadata = document.metadata or {}
    source_raw = str(metadata.get("source", "unknown"))
    source_file = os.path.basename(source_raw).lower()
    page = metadata.get("page", 0)
    try:
        page_int = int(page)
    except (TypeError, ValueError):
        page_int = 0

    section = str(metadata.get("section", "")).strip().lower()
    content_normalized = re.sub(r"\s+", " ", (document.page_content or "").strip())

    fingerprint = f"{source_file}|{page_int}|{section}|{content_normalized}"
    return hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()


def split_into_sections(text: str) -> List[Tuple[str, str]]:
    """
    Split a page's text into (section_name, section_text) pairs based on headings.
    """
    lines = text.split("\n")
    sections: List[Tuple[str, str]] = []

    current_heading = "Document Overview"
    current_lines: List[str] = []

    for line in lines:
        numbered_match = _NUMBERED_HEADING_RE.match(line)
        standalone_match = _STANDALONE_HEADING_RE.match(line)

        if numbered_match or standalone_match:
            body = "\n".join(current_lines).strip()
            if body:
                sections.append((current_heading, body))
            heading = (
                numbered_match.group(1).strip()
                if numbered_match
                else standalone_match.group(1).strip()
            )
            current_heading = heading
            current_lines = [heading]
        else:
            current_lines.append(line)

    final_body = "\n".join(current_lines).strip()
    if final_body:
        sections.append((current_heading, final_body))

    return sections


def split_documents(
    documents: List[Document],
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
) -> List[Document]:
    """
    Split extracted documents into section-aware, metadata-enriched chunks.

    Preserves complete policy sections whenever they fit within `chunk_size`,
    falling back to sentence-aware RecursiveCharacterTextSplitter only when a
    single section exceeds `chunk_size`.
    """
    if not documents:
        raise ValueError("No documents provided for chunking.")

    if chunk_size <= 0:
        raise ValueError("chunk_size must be a positive integer.")

    if chunk_overlap < 0 or chunk_overlap >= chunk_size:
        raise ValueError("chunk_overlap must be >= 0 and < chunk_size.")

    text_splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        separators=["\n\n", "\n", ". ", "; ", " ", ""],
        keep_separator=True,
    )

    chunks: List[Document] = []
    seen_ids = set()
    chunk_index = 0

    for doc in documents:
        base_metadata = dict(doc.metadata or {})
        cleaned_text = normalize_text(doc.page_content)
        if not cleaned_text:
            continue

        source_path = str(base_metadata.get("source", "Unknown document"))
        source_file = os.path.basename(source_path)
        page_raw = base_metadata.get("page", 0)
        try:
            page_idx = int(page_raw)
        except (TypeError, ValueError):
            page_idx = 0

        sections = split_into_sections(cleaned_text)

        for section_name, section_text in sections:
            section_type = classify_section_type(section_name)

            # Keep intact sections as a single chunk whenever they fit
            if len(section_text) <= chunk_size:
                pieces = [section_text]
            else:
                pieces = text_splitter.split_text(section_text)
                # Ensure continuation chunks retain their heading context
                pieces = [
                    piece if piece.startswith(section_name) else f"{section_name}\n{piece}"
                    for piece in pieces
                ]

            for piece in pieces:
                piece = piece.strip()
                if not piece:
                    continue

                metadata = {
                    **base_metadata,
                    "source": source_path,
                    "source_file": source_file,
                    "page": page_idx,
                    "page_number": page_idx + 1,
                    "section": section_name,
                    "chunk_type": section_type,
                    "chunk_index": chunk_index,
                }

                chunk = Document(page_content=piece, metadata=metadata)
                chunk_id = generate_chunk_id(chunk)
                chunk.metadata["chunk_id"] = chunk_id

                # Guard against duplicate chunks within the same split run
                if chunk_id in seen_ids:
                    logger.debug("Skipping duplicate chunk during split: %s", chunk_id[:12])
                    continue

                seen_ids.add(chunk_id)
                chunks.append(chunk)
                chunk_index += 1

    if not chunks:
        raise ValueError("No chunks were generated.")

    logger.info(
        "Generated %d unique section-aware chunk(s) (chunk_size=%d, overlap=%d)",
        len(chunks),
        chunk_size,
        chunk_overlap,
    )
    return chunks


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    )

    if __package__:
        from .ingestion import load_pdf
    else:
        from ingestion import load_pdf

    pdf_path = "data/documents/sample_employee_handbook.pdf"
    documents = load_pdf(pdf_path)
    chunks = split_documents(documents)

    print(f"\nTotal documents: {len(documents)}")
    print(f"Total unique chunks: {len(chunks)}")

    for index, chunk in enumerate(chunks, start=1):
        print(f"\n--- Chunk {index} [{chunk.metadata['section']}] ({chunk.metadata['chunk_type']}, {len(chunk.page_content)} chars) ---")
        print(chunk.page_content)
        print(f"ID: {chunk.metadata['chunk_id'][:16]}... | Page: {chunk.metadata['page_number']} | Source: {chunk.metadata['source_file']}")
