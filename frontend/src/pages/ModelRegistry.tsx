import { useQuery } from "@tanstack/react-query";
import { Cpu, FileCode2, RefreshCw } from "lucide-react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { analyticsService } from "@/services/rag.service";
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
import { formatNumber, formatScore } from "@/utils/cn";

export default function ModelRegistry() {
  const { isAuthenticated } = useAuth();
  const modelsQuery = useQuery({
    queryKey: ["models-registry"],
    queryFn: analyticsService.models,
    enabled: isAuthenticated,
    retry: 0,
  });

  const models = modelsQuery.data?.models ?? [];
  const activePrompt = modelsQuery.data?.active_prompt;

  const chartData = models.map((m) => ({
    name: m.model_id,
    contextK: Math.round(m.max_context_tokens / 1000),
  }));

  return (
    <div>
      <PageHeader
        title="Model Registry"
        description="Registered LLM models, context limits, active prompt versioning, and provider configuration."
        actions={
          <Button
            variant="outline"
            size="sm"
            onClick={() => modelsQuery.refetch()}
            disabled={!isAuthenticated}
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Refresh
          </Button>
        }
      />

      <AuthBanner />
      {modelsQuery.isError && <ErrorBanner message={extractApiError(modelsQuery.error)} />}

      <div className="mb-6 grid gap-4 sm:grid-cols-3">
        <KpiCard
          label="Registered Models"
          value={modelsQuery.data ? String(models.length) : "—"}
          hint="No API keys exposed"
          icon={Cpu}
          tone="info"
        />
        <KpiCard
          label="Active Prompt Version"
          value={activePrompt ? `v${activePrompt.version}` : "—"}
          hint={activePrompt?.name ?? "Prompt registry"}
          icon={FileCode2}
        />
        <KpiCard
          label="Active Prompt Score"
          value={activePrompt?.score != null ? formatScore(activePrompt.score) : "No data"}
          hint="From prompt_optimizer registry"
          icon={FileCode2}
          tone="success"
        />
      </div>

      {modelsQuery.isLoading ? (
        <Skeleton className="h-64 w-full" />
      ) : models.length === 0 ? (
        <EmptyState
          icon={Cpu}
          title="No model registry data"
          description="Connect your API key to inspect registered models from /api/v2/models."
        />
      ) : (
        <div className="grid gap-4 lg:grid-cols-3">
          <Card className="lg:col-span-2">
            <CardHeader>
              <CardTitle>Models Catalog</CardTitle>
              <CardDescription>Provider tiers, context windows, and operational status</CardDescription>
            </CardHeader>
            <CardContent>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-border text-muted-foreground">
                    <tr>
                      <th className="pb-2 font-medium">Model</th>
                      <th className="pb-2 font-medium">Provider</th>
                      <th className="pb-2 font-medium">Tier</th>
                      <th className="pb-2 font-medium">Max Context</th>
                      <th className="pb-2 font-medium">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/60">
                    {models.map((m) => (
                      <tr key={m.model_id} className="hover:bg-accent/40">
                        <td className="py-2.5 font-mono font-medium">{m.model_id}</td>
                        <td className="py-2.5 capitalize text-muted-foreground">{m.provider}</td>
                        <td className="py-2.5">
                          <Badge tone="neutral">{m.tier}</Badge>
                        </td>
                        <td className="py-2.5 tabular-nums">
                          {formatNumber(m.max_context_tokens)} tokens
                        </td>
                        <td className="py-2.5">
                          <Badge tone={m.status === "active" ? "success" : "info"}>
                            {m.status}
                          </Badge>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Context Window (K tokens)</CardTitle>
              <CardDescription>Comparison across registered models</CardDescription>
            </CardHeader>
            <CardContent className="h-56">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={chartData} layout="vertical">
                  <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.12)" />
                  <XAxis type="number" tick={{ fontSize: 10 }} />
                  <YAxis type="category" dataKey="name" width={120} tick={{ fontSize: 10 }} />
                  <Tooltip />
                  <Bar dataKey="contextK" name="Context (K)" fill="#6366f1" radius={[0, 4, 4, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </CardContent>
          </Card>
        </div>
      )}

      {activePrompt && (
        <Card className="mt-6">
          <CardHeader>
            <CardTitle>Active Prompt Configuration</CardTitle>
            <CardDescription>{activePrompt.notes}</CardDescription>
          </CardHeader>
          <CardContent className="flex flex-wrap items-center justify-between gap-4 text-xs">
            <div>
              <span className="text-muted-foreground">Name:</span>{" "}
              <span className="font-mono">{activePrompt.name}</span>
            </div>
            <div>
              <span className="text-muted-foreground">Version:</span>{" "}
              <Badge tone="info">v{activePrompt.version}</Badge>
            </div>
            <div>
              <span className="text-muted-foreground">Registered:</span>{" "}
              {new Date(activePrompt.created_at_utc).toLocaleString()}
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
