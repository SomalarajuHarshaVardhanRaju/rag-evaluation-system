import { apiClient } from "./api";
import type {
  DocumentItem,
  EvaluationHistoryResponse,
  HealthResponse,
  ModelItem,
  ObservabilitySummaryResponse,
  RAGResponse,
  ReadinessResponse,
  RedTeamReport,
  SLOReport,
} from "@/types/api";

export const systemService = {
  health: async () => (await apiClient.get<HealthResponse>("/health")).data,
  ready: async () => (await apiClient.get<ReadinessResponse>("/ready")).data,
  metrics: async () => (await apiClient.get<string>("/metrics", { responseType: "text" as never })).data,
  settings: async () => (await apiClient.get<Record<string, unknown>>("/api/v2/settings")).data,
  collections: async () =>
    (await apiClient.get<{ collections: Array<{ name: string; count: number }> }>("/api/v2/collections")).data,
  cacheStats: async () =>
    (await apiClient.get<{ entries: number; hits: number; misses: number; hit_rate: number; backend: string }>("/api/v2/cache/stats")).data,
};

export const chatService = {
  query: async (body: { question: string; top_k?: number; use_hybrid?: boolean; use_reranker?: boolean }) =>
    (await apiClient.post<RAGResponse>("/api/v1/query", body)).data,
  chat: async (body: {
    question: string;
    history: Array<{ role: "user" | "assistant"; content: string }>;
    session_id?: string;
    top_k?: number;
  }) => (await apiClient.post<RAGResponse>("/api/v1/chat", body)).data,
  agenticQuery: async (body: { question: string; top_k?: number; max_iterations?: number; thread_id?: string }) =>
    (
      await apiClient.post<{
        answer: string;
        verified: boolean;
        grounding_score: number;
        iterations: number;
        trace: Array<{ node: string; iteration: number; duration_ms: number; detail: string }>;
      }>("/api/v2/agentic/query", body)
    ).data,
  multiAgentQuery: async (body: { question: string; top_k?: number }) =>
    (
      await apiClient.post<{
        answer: string;
        plan: string[];
        evaluation: { grounding_score?: number; passed?: boolean };
        agent_timings_ms: Record<string, number>;
      }>("/api/v2/multi-agent/query", body)
    ).data,
  feedback: async (body: { request_id: string; rating: number; helpful: boolean; comment?: string }) =>
    (await apiClient.post("/api/v1/feedback", body)).data,
};

export const documentsService = {
  list: async () => (await apiClient.get<{ documents: DocumentItem[] }>("/api/v2/documents")).data,
  upload: async (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return (
      await apiClient.post<{
        name: string;
        status: string;
        chunks_total: number;
        chunks_added: number;
        chunks_skipped: number;
      }>("/api/v2/documents/upload", form, {
        headers: { "Content-Type": "multipart/form-data" },
      })
    ).data;
  },
  remove: async (name: string) =>
    (await apiClient.delete(`/api/v2/documents/${encodeURIComponent(name)}`)).data,
};

export const evaluationService = {
  history: async () => (await apiClient.get<EvaluationHistoryResponse>("/api/v2/evaluation/history")).data,
  latest: async () => (await apiClient.get("/api/v1/evaluation/latest")).data,
};

export const analyticsService = {
  observability: async (limit = 50) =>
    (await apiClient.get<ObservabilitySummaryResponse>(`/api/v2/observability/summary?limit=${limit}`)).data,
  traceSpans: async (requestId: string) =>
    (
      await apiClient.get<{
        request_id: string;
        spans: Array<{
          span_id: string;
          operation_name: string;
          duration_ms: number;
          status: string;
          error_details: string | null;
        }>;
      }>(`/api/v2/observability/traces/${encodeURIComponent(requestId)}`)
    ).data,
  slos: async () => (await apiClient.get<SLOReport>("/api/v2/slos")).data,
  models: async () =>
    (
      await apiClient.get<{
        models: ModelItem[];
        active_prompt: { name: string; version: number; score: number | null; notes: string; created_at_utc: string };
      }>("/api/v2/models")
    ).data,
  securityOverview: async () =>
    (
      await apiClient.get<{
        api_auth_configured: boolean;
        rbac_roles: Record<string, string[]>;
        entra_id: Record<string, string | null>;
        guardrails: Record<string, unknown>;
        auth_method: string;
      }>("/api/v2/security/overview")
    ).data,
  checkGuardrails: async (text: string) =>
    (
      await apiClient.post<{
        allowed: boolean;
        sanitized_text: string;
        violations: string[];
        pii_detected: string[];
        injection_signals: string[];
      }>("/api/v2/guardrails/check", { text })
    ).data,
  runRedTeam: async () => (await apiClient.post<RedTeamReport>("/api/v2/red-team/run")).data,
};
