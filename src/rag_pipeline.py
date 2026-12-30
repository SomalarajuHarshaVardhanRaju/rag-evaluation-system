"""
RAG Pipeline with Optimized Hybrid Retrieval, Local Reranking & Source Citations.

Preserves backward compatibility with Modules 6, 15, and evaluation scripts:
- Module exports: `llm`, `prompt`, `extract_text`, `format_sources`,
  `generate_answer` (returns str with citations appended).
- Added helper: `generate_answer_with_sources` (returns dict with answer,
  source_documents, and formatted sources).
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

from dotenv import load_dotenv
from langchain_core.documents import Document
from langchain_core.prompts import ChatPromptTemplate
from langchain_google_genai import ChatGoogleGenerativeAI

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.llm_resilience import get_resilience_config, invoke_llm_with_resilience
from src.prompt_security import DEFENSIVE_SYSTEM_RULES, build_untrusted_context
from src.retriever import get_retriever

load_dotenv(PROJECT_ROOT / ".env")

logger = logging.getLogger(__name__)

_resilience_cfg = get_resilience_config()

# Initialize the Gemini LLM with explicit timeout
llm = ChatGoogleGenerativeAI(
    model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
    temperature=0,
    timeout=_resilience_cfg.timeout_seconds,
)

# Defensive prompt treating retrieved documents strictly as untrusted data
prompt = ChatPromptTemplate.from_template(
    "You are a helpful AI assistant that answers questions using retrieved documents.\n\n"
    + DEFENSIVE_SYSTEM_RULES
    + "\n\nContext:\n{context}\n\nQuestion:\n{question}\n\nAnswer:"
)


def extract_text(response: Any) -> str:
    """Extract text from Gemini's response format."""
    content = response.content

    if isinstance(content, str):
        return content.strip()

    if isinstance(content, list):
        text_parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                text_parts.append(item.get("text", ""))
        return "\n".join(text_parts).strip()

    return str(content).strip()


def format_sources(
    documents: List[Document],
    include_section: bool = False,
) -> List[str]:
    """Format unique source document names, page numbers, and optional section names."""
    sources: List[str] = []
    seen = set()

    for doc in documents:
        metadata = doc.metadata or {}

        source_path = metadata.get("source", "Unknown document")
        source_name = os.path.basename(str(source_path))

        # PyPDFLoader uses zero-based page numbers
        page_number = metadata.get("page")
        if page_number is not None:
            page_display = int(page_number) + 1
        else:
            page_display = "Unknown"

        section = metadata.get("section")
        if include_section and section:
            source_reference = f"{source_name}, Page {page_display} ({section})"
        else:
            source_reference = f"{source_name}, Page {page_display}"

        if source_reference not in seen:
            seen.add(source_reference)
            sources.append(source_reference)

    return sources


def generate_answer_with_sources(
    question: str,
    k: int = 3,
    use_hybrid: bool = True,
    use_reranker: bool = True,
) -> Dict[str, Any]:
    """
    Run optimized hybrid retrieval + reranking and generate a grounded answer.

    Returns a dictionary containing `answer`, `raw_answer`, `source_documents`,
    and formatted `sources`.
    """
    if not question or not question.strip():
        raise ValueError("Question cannot be empty.")

    retriever = get_retriever(
        k=k,
        use_hybrid=use_hybrid,
        use_reranker=use_reranker,
    )
    documents = retriever.invoke(question)

    if not documents:
        fallback = "I don't have enough information in the provided documents."
        return {
            "question": question,
            "raw_answer": fallback,
            "answer": fallback,
            "source_documents": [],
            "sources": [],
        }

    context, injection_signals = build_untrusted_context(documents)
    if injection_signals:
        logger.warning(
            "Detected %d prompt-injection heuristic signal(s) in retrieved content: %s",
            len(injection_signals),
            ", ".join(injection_signals),
        )

    formatted_prompt = prompt.invoke(
        {
            "context": context,
            "question": question,
        }
    )

    response = invoke_llm_with_resilience(
        lambda: llm.invoke(formatted_prompt),
        operation="rag_pipeline_generation",
    )
    raw_answer = extract_text(response)
    sources = format_sources(documents)

    answer_with_citations = raw_answer
    if sources:
        citation_text = "\n\nSources:\n" + "\n".join(
            f"- {source}" for source in sources
        )
        answer_with_citations += citation_text

    return {
        "question": question,
        "raw_answer": raw_answer,
        "answer": answer_with_citations,
        "source_documents": documents,
        "sources": sources,
    }


def generate_answer(question: str, k: int = 3) -> str:
    """Generate a grounded answer with source citations (preserves Module 15 return type)."""
    result = generate_answer_with_sources(question=question, k=k)
    return result["answer"]


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    )

    question = "How many annual paid leave days are employees entitled to?"
    answer = generate_answer(question)

    print("\nQuestion:")
    print(question)
    print("\nAnswer:")
    print(answer)
