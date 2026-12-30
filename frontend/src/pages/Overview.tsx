import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  Award,
  CheckCircle2,
  Clock,
  Coins,
  DollarSign,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { analyticsService, evaluationService, systemService } from "@/services/rag.service";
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
import { formatMs, formatNumber, formatScore } from "@/utils/cn";

export default function Overview() {
  const { isAuthenticated } = useAuth();
  const [range, setRange] = useState<"24h" | "7d" | "30d">("7d");

  const healthQuery = useQuery({ queryKey: ["system-health"], queryFn: systemService.health });
  const readyQuery = useQuery({ queryKey: ["system-ready"], queryFn: systemService.ready });
  const obsQuery = useQuery({
    queryKey: ["observability-summary", range],
    queryFn: () => analyticsService.observability(range === "24h" ? 25 : 50),
    enabled: isAuthenticated,
    retry: 0,
  });
  const evalQuery = useQuery({
    queryKey: ["evaluation-history"],
    queryFn: evaluationService.history,
    enabled: isAuthenticated,
    retry: 0,
  });

  const handleRefresh = () => {
    healthQuery.refetch();
    readyQuery.refetch();
    if (isAuthenticated) {
      obsQuery.refetch();
      evalQuery.refetch();
    }
  };

  const obs = obsQuery.data?.summary;
  const optEval = evalQuery.data?.optimized?.summary;
  const baseEval = evalQuery.data?.baseline?.summary;
  const isReady = readyQuery.data?.status === "ready";

  const evalCompareData = evalQuery.data?.comparison?.metrics
    ? Object.entries(evalQuery.data.comparison.metrics).map(([metric, vals]) => ({
        metric: metric.replace(/_/g, " "),
        baseline: Number(vals.baseline.toFixed(4)),
        optimized: Number(vals.optimized.toFixed(4)),
      }))
    : [];

  return (
    <div>
      <PageHeader
        title="Welcome to RAG Intelligence"
        description="Real-time overview of retrieval quality, latency, token consumption, and platform health."
        actions={
          <>
            <div className="flex rounded-lg border border-border bg-card p-0.5">
              {(["24h", "7d", "30d"] as const).map((r) => (
                <button
                  key={r}
                  type="button"
                  onClick={() => setRange(r)}
                  className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                    range === r
                      ? "bg-primary/15 text-primary"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {r}
                </button>
              ))}
            </div>
            <Button variant="outline" size="sm" onClick={handleRefresh}>
              <RefreshCw className="h-3.5 w-3.5" />
              Refresh
            </Button>
          </>
        }
      />

      <AuthBanner />
      {obsQuery.isError && <ErrorBanner message={extractApiError(obsQuery.error)} onRetry={handleRefresh} />}

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-6">
        <KpiCard
          label="Total Requests"
          value={obs ? formatNumber(obs.total_requests) : "—"}
          hint={obs ? `${obs.successful_requests} ok · ${obs.failed_requests} err` : "Requires API key"}
          icon={Activity}
          tone="info"
        />
        <KpiCard
          label="Avg Latency"
          value={obs ? formatMs(obs.avg_latency_ms) : "—"}
          hint={obs?.p95_latency_ms != null ? `P95: ${formatMs(obs.p95_latency_ms)}` : "No latency data"}
          icon={Clock}
        />
        <KpiCard
          label="RAG Quality Score"
          value={optEval?.overall_average != null ? formatScore(optEval.overall_average) : "—"}
          hint={
            baseEval?.overall_average != null
              ? `Baseline: ${formatScore(baseEval.overall_average)}`
              : "From saved report"
          }
          icon={Award}
          tone="success"
        />
        <KpiCard
          label="Token Consumption"
          value={obs ? formatNumber(obs.total_tokens) : "—"}
          hint={obs ? `In ${formatNumber(obs.total_input_tokens)} · Out ${formatNumber(obs.total_output_tokens)}` : "No token data"}
          icon={Coins}
        />
        <KpiCard
          label="Estimated AI Cost"
          value={
            obs?.total_cost_usd != null
              ? `$${obs.total_cost_usd.toFixed(4)}`
              : obs
                ? "Unconfigured"
                : "—"
          }
          hint={obs ? "Estimated via pricing.json" : "Requires API key"}
          icon={DollarSign}
          tone="warning"
        />
        <KpiCard
          label="System Availability"
          value={readyQuery.isLoading ? "..." : isReady ? "Ready" : "Degraded"}
          hint={
            readyQuery.data
              ? `${readyQuery.data.unique_chunks ?? 0} unique chunks`
              : "Checking /ready"
          }
          icon={ShieldCheck}
          tone={isReady ? "success" : "danger"}
        />
      </div>

      <div className="mt-6 grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Request Volume Over Time</CardTitle>
            <CardDescription>Aggregated from SQLite observability telemetry</CardDescription>
          </CardHeader>
          <CardContent className="h-64">
            {obsQuery.isLoading ? (
              <Skeleton className="h-full w-full" />
            ) : obsQuery.data?.timeseries?.length ? (
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={obsQuery.data.timeseries}>
                  <defs>
                    <linearGradient id="reqGrad" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#6366f1" stopOpacity={0.35} />
                      <stop offset="95%" stopColor="#6366f1" stopOpacity={0} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.12)" />
                  <XAxis dataKey="time_bucket" tick={{ fontSize: 11 }} />
                  <YAxis tick={{ fontSize: 11 }} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "hsl(var(--card))",
                      borderColor: "hsl(var(--border))",
                      borderRadius: "8px",
                      fontSize: "12px",
                    }}
                  />
                  <Area
                    type="monotone"
                    dataKey="requests"
                    stroke="#6366f1"
                    fill="url(#reqGrad)"
                    strokeWidth={2}
                  />
                </AreaChart>
              </ResponsiveContainer>
            ) : (
              <EmptyState
                icon={Activity}
                title="No traffic recorded yet"
                description="Send requests via AI Playground or the FastAPI backend to populate live volume charts."
              />
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>RAG Quality Comparison</CardTitle>
            <CardDescription>Baseline vs optimized metrics loaded from saved RAGAS reports</CardDescription>
          </CardHeader>
          <CardContent className="h-64">
            {evalQuery.isLoading ? (
              <Skeleton className="h-full w-full" />
            ) : evalCompareData.length ? (
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={evalCompareData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.12)" />
                  <XAxis dataKey="metric" tick={{ fontSize: 10 }} />
                  <YAxis domain={[0, 1]} tick={{ fontSize: 11 }} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "hsl(var(--card))",
                      borderColor: "hsl(var(--border))",
                      borderRadius: "8px",
                      fontSize: "12px",
                    }}
                  />
                  <Bar dataKey="baseline" name="Baseline" fill="#475569" radius={[4, 4, 0, 0]} />
                  <Bar dataKey="optimized" name="Optimized" fill="#8b5cf6" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            ) : (
              <EmptyState
                icon={Award}
                title="No evaluation report data"
                description="Connect your API key to load saved baseline and optimized RAGAS evaluation reports."
              />
            )}
          </CardContent>
        </Card>
      </div>

      <div className="mt-6 grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>Recent API Requests</CardTitle>
            <CardDescription>Latest traced requests captured by FastAPI middleware</CardDescription>
          </CardHeader>
          <CardContent>
            {obsQuery.data?.recent_traces?.length ? (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-border text-muted-foreground">
                    <tr>
                      <th className="pb-2 font-medium">Endpoint</th>
                      <th className="pb-2 font-medium">Status</th>
                      <th className="pb-2 font-medium">Latency</th>
                      <th className="pb-2 font-medium">Timestamp</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/60">
                    {obsQuery.data.recent_traces.slice(0, 6).map((t) => (
                      <tr key={t.request_id} className="hover:bg-accent/40">
                        <td className="py-2 font-mono text-[11px]">{t.endpoint}</td>
                        <td className="py-2">
                          <Badge tone={t.status_code < 400 ? "success" : "danger"}>
                            {t.status_code}
                          </Badge>
                        </td>
                        <td className="py-2 tabular-nums">{formatMs(t.total_latency_ms)}</td>
                        <td className="py-2 text-muted-foreground">
                          {new Date(t.timestamp_utc).toLocaleString()}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="py-6 text-center text-xs text-muted-foreground">
                No recent API request traces available.
              </p>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>System Health</CardTitle>
            <CardDescription>Live probe results from /health and /ready</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            <div className="flex items-center justify-between rounded-lg border border-border p-2.5">
              <span className="text-muted-foreground">FastAPI Service</span>
              <Badge tone={healthQuery.data ? "success" : "danger"}>
                <CheckCircle2 className="h-3 w-3" />
                {healthQuery.data?.status ?? "offline"}
              </Badge>
            </div>
            <div className="flex items-center justify-between rounded-lg border border-border p-2.5">
              <span className="text-muted-foreground">ChromaDB Collection</span>
              <span className="font-mono text-[11px]">{readyQuery.data?.collection_name ?? "—"}</span>
            </div>
            <div className="flex items-center justify-between rounded-lg border border-border p-2.5">
              <span className="text-muted-foreground">Duplicate Chunks</span>
              <span className="tabular-nums">{readyQuery.data?.duplicate_chunks ?? "—"}</span>
            </div>
            <div className="flex items-center justify-between rounded-lg border border-border p-2.5">
              <span className="text-muted-foreground">Gemini API Key</span>
              <Badge tone={readyQuery.data?.google_api_key_configured ? "success" : "warning"}>
                {readyQuery.data?.google_api_key_configured ? "Configured" : "Missing"}
              </Badge>
            </div>
            <div className="flex items-center justify-between rounded-lg border border-border p-2.5">
              <span className="text-muted-foreground">API Auth</span>
              <Badge tone={readyQuery.data?.rag_api_auth_configured ? "success" : "warning"}>
                {readyQuery.data?.rag_api_auth_configured ? "Enabled" : "Not Set"}
              </Badge>
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
