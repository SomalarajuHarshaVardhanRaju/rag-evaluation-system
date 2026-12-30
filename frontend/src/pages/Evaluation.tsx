import { useQuery } from "@tanstack/react-query";
import { Award, Download, RefreshCw, ShieldCheck } from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  PolarAngleAxis,
  PolarGrid,
  Radar,
  RadarChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { evaluationService } from "@/services/rag.service";
import { extractApiError } from "@/services/api";
import { useAuth } from "@/context/AuthContext";
import { AuthBanner, ErrorBanner, KpiCard, PageHeader } from "@/components/common/StatusStates";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  EmptyState,
  Skeleton,
} from "@/components/ui/primitives";
import { formatScore } from "@/utils/cn";

const METRIC_KEYS = [
  { key: "faithfulness", label: "Faithfulness" },
  { key: "answer_relevancy", label: "Answer Relevancy" },
  { key: "context_precision", label: "Context Precision" },
  { key: "context_recall", label: "Context Recall" },
  { key: "answer_correctness", label: "Answer Correctness" },
] as const;

export default function Evaluation() {
  const { isAuthenticated } = useAuth();
  const evalQuery = useQuery({
    queryKey: ["evaluation-history"],
    queryFn: evaluationService.history,
    enabled: isAuthenticated,
    retry: 0,
  });

  const optimized = evalQuery.data?.optimized;
  const baseline = evalQuery.data?.baseline;
  const optMetrics = optimized?.summary?.metrics ?? {};
  const baseMetrics = baseline?.summary?.metrics ?? {};

  const radarData = METRIC_KEYS.map(({ key, label }) => ({
    metric: label,
    baseline: baseMetrics[key]?.mean ?? 0,
    optimized: optMetrics[key]?.mean ?? 0,
  }));

  const downloadJson = () => {
    if (!optimized) return;
    const blob = new Blob([JSON.stringify(optimized, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "ragas_evaluation_report.json";
    a.click();
    URL.revokeObjectURL(url);
  };

  const downloadCsv = () => {
    if (!optimized?.results?.length) return;
    const headers = [
      "id",
      "category",
      "question",
      "faithfulness",
      "answer_relevancy",
      "context_precision",
      "context_recall",
      "answer_correctness",
      "overall_score",
    ];
    const rows = optimized.results.map((r) =>
      headers
        .map((h) => {
          const val = (r as Record<string, unknown>)[h] ?? "";
          return `"${String(val).replace(/"/g, '""')}"`;
        })
        .join(",")
    );
    const blob = new Blob([[headers.join(","), ...rows].join("\n")], { type: "text/csv" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "ragas_evaluation_report.csv";
    a.click();
    URL.revokeObjectURL(url);
  };

  const gatePass =
    (optimized?.summary?.overall_average ?? 0) >= 0.85 &&
    (optMetrics.faithfulness?.mean ?? 0) >= 0.9;

  return (
    <div>
      <PageHeader
        title="RAG Evaluation"
        description="Baseline vs optimized RAGAS metrics, radar visualization, and per-question audit reports."
        actions={
          <>
            <Button variant="outline" size="sm" onClick={downloadCsv} disabled={!optimized}>
              <Download className="h-3.5 w-3.5" />
              CSV
            </Button>
            <Button variant="outline" size="sm" onClick={downloadJson} disabled={!optimized}>
              <Download className="h-3.5 w-3.5" />
              JSON
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => evalQuery.refetch()}
              disabled={!isAuthenticated}
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Refresh
            </Button>
          </>
        }
      />

      <AuthBanner />
      {evalQuery.isError && <ErrorBanner message={extractApiError(evalQuery.error)} />}

      <div className="mb-6 grid gap-4 sm:grid-cols-2 xl:grid-cols-6">
        <KpiCard
          label="Overall Score"
          value={formatScore(optimized?.summary?.overall_average)}
          hint={
            optimized ? `Gate: ${gatePass ? "PASS" : "FAIL"} (${optimized.summary.quality_band})` : "From saved report"
          }
          icon={ShieldCheck}
          tone={optimized ? (gatePass ? "success" : "danger") : "default"}
        />
        {METRIC_KEYS.map(({ key, label }) => {
          const val = optMetrics[key]?.mean;
          const base = baseMetrics[key]?.mean;
          return (
            <KpiCard
              key={key}
              label={label}
              value={formatScore(val)}
              hint={base != null ? `Baseline: ${formatScore(base)}` : "No baseline"}
              icon={Award}
              tone={val != null && val >= 0.85 ? "success" : "default"}
            />
          );
        })}
      </div>

      {evalQuery.isLoading ? (
        <Skeleton className="h-72 w-full" />
      ) : !optimized ? (
        <EmptyState
          icon={Award}
          title="No RAGAS evaluation report loaded"
          description="Connect your API key to retrieve saved reports from /api/v2/evaluation/history."
        />
      ) : (
        <>
          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle>RAGAS Radar Profile</CardTitle>
                <CardDescription>Balanced view across all five evaluation dimensions</CardDescription>
              </CardHeader>
              <CardContent className="h-72">
                <ResponsiveContainer width="100%" height="100%">
                  <RadarChart data={radarData}>
                    <PolarGrid stroke="rgba(148,163,184,0.2)" />
                    <PolarAngleAxis dataKey="metric" tick={{ fontSize: 11 }} />
                    <Radar
                      name="Baseline"
                      dataKey="baseline"
                      stroke="#64748b"
                      fill="#64748b"
                      fillOpacity={0.25}
                    />
                    <Radar
                      name="Optimized"
                      dataKey="optimized"
                      stroke="#8b5cf6"
                      fill="#8b5cf6"
                      fillOpacity={0.35}
                    />
                    <Legend />
                    <Tooltip />
                  </RadarChart>
                </ResponsiveContainer>
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle>Baseline vs Optimized</CardTitle>
                <CardDescription>Measured impact of hybrid search, RRF, and reranking</CardDescription>
              </CardHeader>
              <CardContent className="h-72">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={radarData}>
                    <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.12)" />
                    <XAxis dataKey="metric" tick={{ fontSize: 10 }} />
                    <YAxis domain={[0, 1]} tick={{ fontSize: 11 }} />
                    <Tooltip />
                    <Legend />
                    <Bar dataKey="baseline" fill="#475569" radius={[4, 4, 0, 0]} />
                    <Bar dataKey="optimized" fill="#6366f1" radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </CardContent>
            </Card>
          </div>

          <Card className="mt-6">
            <CardHeader>
              <CardTitle>Per-Question Evaluation Results</CardTitle>
              <CardDescription>
                {optimized.summary.total_samples} sample(s) · {optimized.summary.samples_with_errors} error(s)
              </CardDescription>
            </CardHeader>
            <CardContent>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-border text-muted-foreground">
                    <tr>
                      <th className="pb-2 font-medium">ID</th>
                      <th className="pb-2 font-medium">Question</th>
                      <th className="pb-2 font-medium">Faith.</th>
                      <th className="pb-2 font-medium">Rel.</th>
                      <th className="pb-2 font-medium">Prec.</th>
                      <th className="pb-2 font-medium">Recall</th>
                      <th className="pb-2 font-medium">Correct.</th>
                      <th className="pb-2 font-medium">Overall</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/60">
                    {optimized.results.map((r) => (
                      <tr key={r.id} className="hover:bg-accent/40">
                        <td className="py-2 font-mono">{r.id}</td>
                        <td className="max-w-xs truncate py-2" title={r.question}>
                          {r.question}
                        </td>
                        <td className="py-2 tabular-nums">{formatScore(r.faithfulness)}</td>
                        <td className="py-2 tabular-nums">{formatScore(r.answer_relevancy)}</td>
                        <td className="py-2 tabular-nums">{formatScore(r.context_precision)}</td>
                        <td className="py-2 tabular-nums">{formatScore(r.context_recall)}</td>
                        <td className="py-2 tabular-nums">{formatScore(r.answer_correctness)}</td>
                        <td className="py-2">
                          <Badge tone={(r.overall_score ?? 0) >= 0.85 ? "success" : "warning"}>
                            {formatScore(r.overall_score)}
                          </Badge>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </CardContent>
          </Card>
        </>
      )}
    </div>
  );
}
