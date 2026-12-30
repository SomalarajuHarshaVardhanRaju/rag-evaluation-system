export interface HealthResponse {
  status: string;
  service: string;
  version: string;
  timestamp_utc: string;
}

export interface ReadinessResponse {
  status: "ready" | "not_ready";
  collection_name: string;
  chroma_path: string;
  total_chunks: number | null;
  unique_chunks: number | null;
  duplicate_chunks: number | null;
  google_api_key_configured: boolean;
  rag_api_auth_configured: boolean;
  details: string | null;
}

export interface SourceItem {
  document: string;
  page: number;
  section: string;
  chunk_type?: string | null;
  snippet: string;
  rerank_score?: number | null;
  rrf_score?: number | null;
  dense_score?: number | null;
  bm25_score?: number | null;
}

export interface TokenUsage {
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
}

export interface RAGResponse {
  request_id: string;
  answer: string;
  sources: SourceItem[];
  source_citations: string[];
  standalone_question?: string | null;
  session_id?: string | null;
  retrieval_latency_ms: number;
  generation_latency_ms: number;
  total_latency_ms: number;
  token_usage?: TokenUsage | null;
}

export interface ObservabilitySummaryResponse {
  db_exists: boolean;
  summary: {
    total_requests: number;
    successful_requests: number;
    failed_requests: number;
    error_rate: number;
    requests_per_minute: number;
    avg_latency_ms: number | null;
    p50_latency_ms: number | null;
    p95_latency_ms: number | null;
    p99_latency_ms: number | null;
    total_input_tokens: number;
    total_output_tokens: number;
    total_tokens: number;
    total_cost_usd: number | null;
    unpriced_records: number;
  };
  timeseries: Array<{
    time_bucket: string;
    requests: number;
    errors: number;
    avg_latency_ms: number;
  }>;
  errors: Array<{ error_category: string; count: number }>;
  retrieval_performance: Record<string, number | null>;
  cost_by_model: Array<{
    model: string;
    provider: string;
    request_count: number;
    input_tokens: number;
    output_tokens: number;
    total_cost_usd: number | null;
  }>;
  recent_traces: Array<{
    request_id: string;
    trace_id: string;
    endpoint: string;
    method: string;
    status_code: number;
    success: number;
    model: string | null;
    total_latency_ms: number;
    source_count: number | null;
    error_type: string | null;
    timestamp_utc: string;
  }>;
  recommendations: string[];
}

export interface EvaluationHistoryResponse {
  baseline: EvaluationReportPayload | null;
  optimized: EvaluationReportPayload | null;
  comparison: {
    overall?: {
      baseline: number;
      optimized: number;
      absolute_change: number;
      percent_change: number;
      baseline_quality_band: string;
      optimized_quality_band: string;
    };
    metrics?: Record<string, { baseline: number; optimized: number; absolute_change: number }>;
    per_question?: Array<{
      id: string;
      category: string;
      baseline_overall: number;
      optimized_overall: number;
    }>;
  } | null;
  experiments: Array<{
    experiment_id: string;
    name: string;
    metrics: Record<string, number>;
    timestamp_utc: string;
  }>;
}

export interface EvaluationReportPayload {
  metadata: Record<string, unknown>;
  summary: {
    total_samples: number;
    samples_with_errors: number;
    overall_average: number | null;
    quality_band: string;
    metrics: Record<string, { mean: number | null; min: number | null; max: number | null; valid_count: number; error_count: number }>;
  };
  results: Array<{
    id: string;
    category: string;
    question: string;
    ground_truth: string;
    answer: string;
    sources: string[];
    faithfulness: number | null;
    answer_relevancy: number | null;
    context_precision: number | null;
    context_recall: number | null;
    answer_correctness: number | null;
    overall_score: number | null;
    errors: string[];
  }>;
}

export interface DocumentItem {
  name: string;
  file_type: string;
  chunks: number;
  status: string;
  sections: string[];
  last_updated: string | null;
  version?: number;
  size_bytes: number | null;
}

export interface ModelItem {
  model_id: string;
  provider: string;
  tier: string;
  max_context_tokens: number;
  tags: string[];
  status: string;
}

export interface SLOReport {
  evaluated_at_utc: string;
  window_days: number;
  overall_status: "PASS" | "BREACH" | "NO_DATA";
  breaches: string[];
  unavailable: string[];
  slos: Array<{
    name: string;
    description: string;
    unit: string;
    comparator: string;
    target: number;
    actual: number | null;
    sample_count: number;
    status: "PASS" | "BREACH" | "NO_DATA";
    error_budget_remaining_pct: number | null;
  }>;
}

export interface RedTeamReport {
  total_tests: number;
  mitigated_count: number;
  vulnerabilities_found: number;
  risk_score_pct: number;
  results: Array<{
    category: string;
    mitigated: boolean;
    severity: string;
    mitigation: string;
  }>;
}
