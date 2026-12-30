"""
Module 18 (Phase 1): Pydantic Request and Response Models for the RAG API.
"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_HISTORY_TOTAL_CHARS = 16000


def _reject_null_bytes(value: str, field_name: str) -> str:
    if "\x00" in value:
        raise ValueError(f"{field_name} must not contain null bytes.")
    return value


class HealthResponse(BaseModel):
    """Liveness check response."""

    status: Literal["ok"] = "ok"
    service: str = "rag-evaluation-api"
    version: str = "1.0.0"
    timestamp_utc: str


class ReadinessResponse(BaseModel):
    """Readiness check response inspecting vector store and env configuration."""

    status: Literal["ready", "not_ready"]
    collection_name: str
    chroma_path: str
    total_chunks: Optional[int] = None
    unique_chunks: Optional[int] = None
    duplicate_chunks: Optional[int] = None
    google_api_key_configured: bool
    rag_api_auth_configured: bool
    details: Optional[str] = None


class SourceItem(BaseModel):
    """Metadata and ranking details for a single retrieved chunk."""

    document: str
    page: int
    section: str = "Unknown"
    chunk_type: Optional[str] = None
    snippet: str
    rerank_score: Optional[float] = None
    rrf_score: Optional[float] = None
    dense_score: Optional[float] = None
    bm25_score: Optional[float] = None


class TokenUsage(BaseModel):
    """LLM token usage counters reported by Gemini when available."""

    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    total_tokens: Optional[int] = None


class QueryRequest(BaseModel):
    """Request body for single-turn RAG query (`POST /api/v1/query`)."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    question: str = Field(..., min_length=1, max_length=2000)
    top_k: int = Field(default=3, ge=1, le=10)
    use_hybrid: bool = True
    use_reranker: bool = True

    @field_validator("question")
    @classmethod
    def validate_question_not_blank(cls, value: str) -> str:
        value = _reject_null_bytes(value, "question").strip()
        if not value:
            raise ValueError("question must not be empty or whitespace only.")
        return value


class ChatMessage(BaseModel):
    """Single message turn in conversational history."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=4000)

    @field_validator("content")
    @classmethod
    def validate_content_safe(cls, value: str) -> str:
        value = _reject_null_bytes(value, "content").strip()
        if not value:
            raise ValueError("content must not be empty or whitespace only.")
        return value


class ChatRequest(BaseModel):
    """Request body for multi-turn conversational RAG (`POST /api/v1/chat`)."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    question: str = Field(..., min_length=1, max_length=2000)
    history: List[ChatMessage] = Field(default_factory=list, max_length=20)
    session_id: Optional[str] = Field(default=None, max_length=128)
    top_k: int = Field(default=3, ge=1, le=10)
    use_hybrid: bool = True
    use_reranker: bool = True

    @field_validator("question")
    @classmethod
    def validate_question_not_blank(cls, value: str) -> str:
        value = _reject_null_bytes(value, "question").strip()
        if not value:
            raise ValueError("question must not be empty or whitespace only.")
        return value

    @field_validator("history")
    @classmethod
    def validate_history_budget(cls, value: List[ChatMessage]) -> List[ChatMessage]:
        total_chars = sum(len(msg.content) for msg in value)
        if total_chars > MAX_HISTORY_TOTAL_CHARS:
            raise ValueError(
                f"Conversation history exceeds maximum allowed size of {MAX_HISTORY_TOTAL_CHARS} characters."
            )
        return value


class RAGResponse(BaseModel):
    """Standardized response for `/api/v1/query` and `/api/v1/chat`."""

    request_id: str
    answer: str
    sources: List[SourceItem]
    source_citations: List[str]
    standalone_question: Optional[str] = None
    session_id: Optional[str] = None
    retrieval_latency_ms: float
    generation_latency_ms: float
    total_latency_ms: float
    token_usage: Optional[TokenUsage] = None


class FeedbackRequest(BaseModel):
    """Request body for user feedback submission (`POST /api/v1/feedback`)."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    request_id: str = Field(..., min_length=1, max_length=128)
    rating: int = Field(..., ge=1, le=5)
    helpful: bool
    comment: Optional[str] = Field(default=None, max_length=1000)

    @field_validator("comment")
    @classmethod
    def validate_comment_safe(cls, value: Optional[str]) -> Optional[str]:
        if value is not None:
            return _reject_null_bytes(value, "comment")
        return value


class EvaluationSummaryResponse(BaseModel):
    """Protected response returning the latest saved RAGAS evaluation summary."""

    metadata: Dict[str, Any]
    summary: Dict[str, Any]


class FeedbackResponse(BaseModel):
    """Response confirming accepted feedback."""

    status: Literal["recorded"] = "recorded"
    feedback_id: str
    request_id: str
    timestamp_utc: str


class ErrorResponse(BaseModel):
    """Consistent structured error payload across all API endpoints."""

    error: str
    detail: str
    request_id: Optional[str] = None
