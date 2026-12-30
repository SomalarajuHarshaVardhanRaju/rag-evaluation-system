"""
Module 43: Modular Multimodal RAG Architecture.

Supports text, PDF, table, image (Pillow metadata + caption hook), OCR hook,
and audio transcription hook. External Gemini multimodal calls are strictly
injectable/configurable so offline unit tests run with zero API calls.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Literal, Optional, Sequence

from langchain_core.documents import Document

from src.retriever import tokenize

Modality = Literal["text", "pdf", "table", "image", "audio"]


@dataclass
class MultimodalItem:
    item_id: str
    modality: Modality
    source: str
    content_text: str
    metadata: Dict[str, Any] = field(default_factory=dict)


def extract_image_metadata(image_path: Path) -> Dict[str, Any]:
    from PIL import Image

    with Image.open(str(image_path)) as img:
        return {"width": img.width, "height": img.height, "mode": img.mode, "format": img.format}


def ingest_multimodal_asset(
    path: str | Path,
    *,
    caption_fn: Optional[Callable[[Path], str]] = None,
    ocr_fn: Optional[Callable[[Path], str]] = None,
    transcribe_fn: Optional[Callable[[Path], str]] = None,
) -> MultimodalItem:
    fpath = Path(path)
    ext = fpath.suffix.lower()

    if ext in (".png", ".jpg", ".jpeg", ".webp"):
        meta = extract_image_metadata(fpath)
        parts = []
        if caption_fn:
            parts.append(f"Caption: {caption_fn(fpath)}")
        if ocr_fn:
            parts.append(f"OCR: {ocr_fn(fpath)}")
        text = "\n".join(parts) or f"Image asset {fpath.name} ({meta['width']}x{meta['height']})"
        return MultimodalItem(fpath.name, "image", str(fpath), text, meta)

    if ext in (".mp3", ".wav", ".m4a", ".ogg"):
        transcript = transcribe_fn(fpath) if transcribe_fn else f"Audio asset {fpath.name} (no transcriber configured)"
        return MultimodalItem(fpath.name, "audio", str(fpath), transcript, {"extension": ext})

    if ext == ".csv":
        return MultimodalItem(fpath.name, "table", str(fpath), fpath.read_text(encoding="utf-8-sig"), {"extension": ext})

    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(fpath))
        text = "\n\n".join((p.extract_text() or "") for p in reader.pages).strip()
        return MultimodalItem(fpath.name, "pdf", str(fpath), text, {"pages": len(reader.pages)})

    return MultimodalItem(fpath.name, "text", str(fpath), fpath.read_text(encoding="utf-8", errors="ignore"), {"extension": ext})


class MultimodalRetriever:
    """Modality-aware lexical retriever producing cited LangChain Documents."""

    def __init__(self, items: Sequence[MultimodalItem] = ()) -> None:
        self.items: List[MultimodalItem] = list(items)

    def add(self, item: MultimodalItem) -> None:
        self.items.append(item)

    def search(
        self,
        query: str,
        *,
        top_k: int = 3,
        modalities: Optional[Sequence[Modality]] = None,
    ) -> List[Document]:
        q_tokens = set(tokenize(query, remove_stopwords=True))
        allowed = set(modalities) if modalities else None
        scored: List[tuple[float, MultimodalItem]] = []

        for item in self.items:
            if allowed and item.modality not in allowed:
                continue
            i_tokens = set(tokenize(item.content_text, remove_stopwords=True))
            score = len(q_tokens & i_tokens) / max(1, len(q_tokens)) if q_tokens else 0.0
            scored.append((score, item))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [
            Document(
                page_content=item.content_text,
                metadata={
                    **item.metadata,
                    "source": item.source,
                    "modality": item.modality,
                    "retrieval_score": round(score, 4),
                },
            )
            for score, item in scored[:top_k]
        ]
