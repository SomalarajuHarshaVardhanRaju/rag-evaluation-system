import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Activity, AlertTriangle, Clock, RefreshCw, Search } from "lucide-react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { analyticsService, systemService } from "@/services/rag.service";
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
  Input,
} from "@/components/ui/primitives";
import { formatMs } from "@/utils/cn";

export default function Observability() {
  const { isAuthenticated } = useAuth();
  const [endpointFilter, setEndpointFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState<"ALL" | "OK" | "ERR">("ALL");
  const [selectedReqId, setSelectedReqId] = useState<string | null>(null);
  const [showMetrics, setShowMetrics] = useState(false);

  const obsQuery = useQuery({
    queryKey: ["observability-summary", "obs"],
    queryFn: () => analyticsService.observability(100),
    enabled: isAuthenticated,
    retry: 0,
  });

  const slosQuery = useQuery({
    queryKey: ["slos"],
    queryFn: analyticsService.slos,
    enabled: isAuthenticated,
    retry: 0,
  });

  const spansQuery = useQuery({
    queryKey: ["trace-spans", selectedReqId],
    queryFn: () => analyticsService.traceSpans(selectedReqId!),
    enabled: Boolean(isAuthenticated && selectedReqId),
    retry: 0,
  });

  const metricsQuery = useQuery({
    queryKey: ["prometheus-metrics"],
    queryFn: systemService.metrics,
    enabled: showMetrics,
    retry: 0,
  });

  const s = obsQuery.data?.summary;
  const filteredTraces = useMemo(() => {
    const q = endpointFilter.trim().toLowerCase();
    return (obsQuery.data?.recent_traces ?? []).filter((t) => {
      const matchEp = !q || t.endpoint.toLowerCase().includes(q) || t.request_id.toLowerCase().includes(q);
      const matchSt =
        statusFilter === "ALL" ||
        (statusFilter === "OK" && t.status_code < 400) ||
        (statusFilter === "ERR" && t.status_code >= 400);
      return matchEp && matchSt;
    });
  }, [obsQuery.data?.recent_traces, endpointFilter, statusFilter]);

  return (
    <div>
      <PageHeader
        title="Observability"
        description="OpenTelemetry traces, latency percentiles (P50/P95/P99), SLO compliance, and Prometheus metrics."
        actions={
          <>
            <Button variant="outline" size="sm" onClick={() => setShowMetrics((prev) => !prev)}>
              {showMetrics ? "Hide /metrics" : "View /metrics"}
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                obsQuery.refetch();
                slosQuery.refetch();
              }}
              disabled={!isAuthenticated}
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Refresh
            </Button>
          </>
        }
      />

      <AuthBanner />
      {obsQuery.isError && <ErrorBanner message={extractApiError(obsQuery.error)} />}

      <div className="mb-6 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <KpiCard
          label="P50 Latency"
          value={s ? formatMs(s.p50_latency_ms) : "—"}
          hint="Median API response"
          icon={Clock}
        />
        <KpiCard
          label="P95 Latency"
          value={s ? formatMs(s.p95_latency_ms) : "—"}
          hint="Tail latency SLO metric"
          icon={Clock}
          tone="info"
        />
        <KpiCard
          label="P99 Latency"
          value={s ? formatMs(s.p99_latency_ms) : "—"}
          hint="Worst 1% requests"
          icon={Clock}
        />
        <KpiCard
          label="Error Rate"
          value={s ? `${(s.error_rate * 100).toFixed(2)}%` : "—"}
          hint={s ? `${s.failed_requests} failed of ${s.total_requests}` : "No telemetry"}
          icon={AlertTriangle}
          tone={s && s.error_rate > 0.05 ? "danger" : "success"}
        />
      </div>

      {showMetrics && (
        <Card className="mb-6">
          <CardHeader>
            <CardTitle>Prometheus Scrape Output (/metrics)</CardTitle>
            <CardDescription>Live text exposition from the FastAPI backend</CardDescription>
          </CardHeader>
          <CardContent>
            <pre className="max-h-64 overflow-auto rounded-lg border border-border bg-background p-3 font-mono text-[11px] text-muted-foreground">
              {metricsQuery.isLoading
                ? "Loading /metrics..."
                : metricsQuery.data || "No metrics output returned."}
            </pre>
          </CardContent>
        </Card>
      )}

      <div className="mb-6 grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Latency Over Time</CardTitle>
            <CardDescription>Average request latency per time bucket</CardDescription>
          </CardHeader>
          <CardContent className="h-56">
            {obsQuery.data?.timeseries?.length ? (
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={obsQuery.data.timeseries}>
                  <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.12)" />
                  <XAxis dataKey="time_bucket" tick={{ fontSize: 10 }} />
                  <YAxis tick={{ fontSize: 11 }} />
                  <Tooltip />
                  <Area
                    type="monotone"
                    dataKey="avg_latency_ms"
                    name="Avg Latency (ms)"
                    stroke="#8b5cf6"
                    fill="#8b5cf6"
                    fillOpacity={0.2}
                  />
                </AreaChart>
              </ResponsiveContainer>
            ) : (
              <EmptyState
                icon={Activity}
                title="No latency timeseries yet"
                description="Send requests to populate latency buckets."
              />
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>SLO Compliance</CardTitle>
            <CardDescription>
              Overall status: {slosQuery.data?.overall_status ?? "No data"}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-2 text-xs">
            {slosQuery.data?.slos?.length ? (
              slosQuery.data.slos.map((slo) => (
                <div
                  key={slo.name}
                  className="flex items-center justify-between rounded-lg border border-border px-3 py-2"
                >
                  <div>
                    <div className="font-medium">{slo.name}</div>
                    <div className="text-[11px] text-muted-foreground">
                      Target {slo.comparator} {slo.target} {slo.unit} · Actual:{" "}
                      {slo.actual ?? "No data"}
                    </div>
                  </div>
                  <Badge
                    tone={
                      slo.status === "PASS"
                        ? "success"
                        : slo.status === "BREACH"
                          ? "danger"
                          : "neutral"
                    }
                  >
                    {slo.status}
                  </Badge>
                </div>
              ))
            ) : (
              <p className="py-8 text-center text-xs text-muted-foreground">
                No SLO report loaded.
              </p>
            )}
          </CardContent>
        </Card>
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader className="flex flex-col justify-between gap-2 sm:flex-row sm:items-center">
            <div>
              <CardTitle>Request Traces</CardTitle>
              <CardDescription>Click a row to inspect OpenTelemetry span durations</CardDescription>
            </div>
            <div className="flex items-center gap-2">
              <div className="relative">
                <Search className="pointer-events-none absolute left-2 top-2 h-3.5 w-3.5 text-muted-foreground" />
                <Input
                  placeholder="Filter endpoint / ID"
                  className="h-7 w-40 pl-7 text-xs"
                  value={endpointFilter}
                  onChange={(e) => setEndpointFilter(e.target.value)}
                />
              </div>
              <select
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value as "ALL" | "OK" | "ERR")}
                className="h-7 rounded-md border border-input bg-background px-2 text-xs"
              >
                <option value="ALL">All</option>
                <option value="OK">2xx / 3xx</option>
                <option value="ERR">4xx / 5xx</option>
              </select>
            </div>
          </CardHeader>
          <CardContent>
            {filteredTraces.length ? (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-border text-muted-foreground">
                    <tr>
                      <th className="pb-2 font-medium">Trace ID</th>
                      <th className="pb-2 font-medium">Endpoint</th>
                      <th className="pb-2 font-medium">Duration</th>
                      <th className="pb-2 font-medium">Status</th>
                      <th className="pb-2 font-medium">Timestamp</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/60">
                    {filteredTraces.map((t) => (
                      <tr
                        key={t.request_id}
                        onClick={() => setSelectedReqId(t.request_id)}
                        className={`cursor-pointer hover:bg-accent/50 ${
                          selectedReqId === t.request_id ? "bg-primary/10" : ""
                        }`}
                      >
                        <td className="py-2 font-mono text-[10px]">
                          {(t.trace_id || t.request_id).slice(0, 12)}...
                        </td>
                        <td className="py-2 font-mono text-[11px]">{t.endpoint}</td>
                        <td className="py-2 tabular-nums">{formatMs(t.total_latency_ms)}</td>
                        <td className="py-2">
                          <Badge tone={t.status_code < 400 ? "success" : "danger"}>
                            {t.status_code}
                          </Badge>
                        </td>
                        <td className="py-2 text-muted-foreground">
                          {new Date(t.timestamp_utc).toLocaleTimeString()}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="py-8 text-center text-xs text-muted-foreground">
                No request traces match your filter.
              </p>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Span Waterfall</CardTitle>
            <CardDescription>
              {selectedReqId ? `Request: ${selectedReqId.slice(0, 14)}...` : "Select a trace row"}
            </CardDescription>
          </CardHeader>
          <CardContent>
            {spansQuery.data?.spans?.length ? (
              <div className="space-y-2">
                {spansQuery.data.spans.map((sp) => (
                  <div
                    key={sp.span_id}
                    className="rounded-lg border border-border bg-secondary/35 p-2.5 text-xs"
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-medium">{sp.operation_name}</span>
                      <Badge tone={sp.status === "OK" ? "success" : "danger"}>
                        {formatMs(sp.duration_ms)}
                      </Badge>
                    </div>
                    {sp.error_details && (
                      <div className="mt-1 text-[10px] text-rose-400">{sp.error_details}</div>
                    )}
                  </div>
                ))}
              </div>
            ) : (
              <p className="py-10 text-center text-xs text-muted-foreground">
                {selectedReqId ? "No span records found for this trace." : "Click any trace on the left."}
              </p>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
