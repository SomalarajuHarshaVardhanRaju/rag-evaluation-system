import { useQuery } from "@tanstack/react-query";
import { Coins, DollarSign, Lightbulb, RefreshCw, Zap } from "lucide-react";
import {
  Bar,
  BarChart,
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
} from "@/components/ui/primitives";
import { formatNumber } from "@/utils/cn";

export default function Analytics() {
  const { isAuthenticated } = useAuth();
  const obsQuery = useQuery({
    queryKey: ["observability-summary", "analytics"],
    queryFn: () => analyticsService.observability(100),
    enabled: isAuthenticated,
    retry: 0,
  });
  const cacheQuery = useQuery({
    queryKey: ["cache-stats"],
    queryFn: systemService.cacheStats,
    enabled: isAuthenticated,
    retry: 0,
  });

  const s = obsQuery.data?.summary;
  const costByModel = obsQuery.data?.cost_by_model ?? [];
  const recs = obsQuery.data?.recommendations ?? [];
  const cache = cacheQuery.data;

  return (
    <div>
      <PageHeader
        title="Analytics & Cost"
        description="Token consumption, configurable cost estimates, semantic cache efficiency, and optimization tips."
        actions={
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              obsQuery.refetch();
              cacheQuery.refetch();
            }}
            disabled={!isAuthenticated}
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Refresh
          </Button>
        }
      />

      <AuthBanner />
      {obsQuery.isError && <ErrorBanner message={extractApiError(obsQuery.error)} />}

      <div className="mb-6 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <KpiCard
          label="Estimated Total Cost"
          value={
            s?.total_cost_usd != null
              ? `$${s.total_cost_usd.toFixed(4)}`
              : s
                ? "Pricing Unconfigured"
                : "—"
          }
          hint={
            s
              ? `${s.unpriced_records} unpriced record(s) · Estimated only`
              : "Configure config/pricing.json"
          }
          icon={DollarSign}
          tone="warning"
        />
        <KpiCard
          label="Input Tokens"
          value={s ? formatNumber(s.total_input_tokens) : "—"}
          hint="Prompt + retrieved context"
          icon={Coins}
          tone="info"
        />
        <KpiCard
          label="Output Tokens"
          value={s ? formatNumber(s.total_output_tokens) : "—"}
          hint="Generated responses"
          icon={Coins}
        />
        <KpiCard
          label="Semantic Cache Hit Rate"
          value={cache ? `${(cache.hit_rate * 100).toFixed(1)}%` : "—"}
          hint={cache ? `${cache.hits} hits · ${cache.misses} misses (${cache.backend})` : "No cache stats"}
          icon={Zap}
          tone="success"
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Token Usage by Model</CardTitle>
            <CardDescription>Aggregated input vs output token volume</CardDescription>
          </CardHeader>
          <CardContent className="h-64">
            {costByModel.length ? (
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={costByModel}>
                  <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.12)" />
                  <XAxis dataKey="model" tick={{ fontSize: 10 }} />
                  <YAxis tick={{ fontSize: 11 }} />
                  <Tooltip />
                  <Bar dataKey="input_tokens" name="Input Tokens" fill="#6366f1" radius={[4, 4, 0, 0]} />
                  <Bar dataKey="output_tokens" name="Output Tokens" fill="#8b5cf6" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            ) : (
              <EmptyState
                icon={Coins}
                title="No model token usage recorded"
                description="Token usage appears once API requests execute against the backend."
              />
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Optimization Recommendations</CardTitle>
            <CardDescription>Generated dynamically by src/cost_optimizer.py</CardDescription>
          </CardHeader>
          <CardContent className="space-y-2.5">
            {recs.length ? (
              recs.map((rec, i) => (
                <div
                  key={i}
                  className="flex items-start gap-2.5 rounded-lg border border-border bg-secondary/35 p-3 text-xs"
                >
                  <Lightbulb className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                  <span>{rec}</span>
                </div>
              ))
            ) : (
              <p className="py-8 text-center text-xs text-muted-foreground">
                No recommendations available yet.
              </p>
            )}
          </CardContent>
        </Card>
      </div>

      {costByModel.length > 0 && (
        <Card className="mt-6">
          <CardHeader>
            <CardTitle>Cost Breakdown by Model (Estimated)</CardTitle>
            <CardDescription>Calculated from configurable rates in config/pricing.json</CardDescription>
          </CardHeader>
          <CardContent>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-border text-muted-foreground">
                  <tr>
                    <th className="pb-2 font-medium">Model</th>
                    <th className="pb-2 font-medium">Provider</th>
                    <th className="pb-2 font-medium">Requests</th>
                    <th className="pb-2 font-medium">Input Tokens</th>
                    <th className="pb-2 font-medium">Output Tokens</th>
                    <th className="pb-2 font-medium">Est. Cost (USD)</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border/60">
                  {costByModel.map((row) => (
                    <tr key={`${row.provider}-${row.model}`}>
                      <td className="py-2 font-mono">{row.model}</td>
                      <td className="py-2 capitalize text-muted-foreground">{row.provider}</td>
                      <td className="py-2 tabular-nums">{row.request_count}</td>
                      <td className="py-2 tabular-nums">{formatNumber(row.input_tokens)}</td>
                      <td className="py-2 tabular-nums">{formatNumber(row.output_tokens)}</td>
                      <td className="py-2">
                        {row.total_cost_usd != null ? (
                          <Badge tone="warning">${row.total_cost_usd.toFixed(6)}</Badge>
                        ) : (
                          <span className="text-muted-foreground">Not configured</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
