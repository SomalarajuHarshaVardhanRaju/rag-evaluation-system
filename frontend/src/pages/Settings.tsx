import { useEffect } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { useQuery } from "@tanstack/react-query";
import { KeyRound, RefreshCw, Save, ShieldCheck } from "lucide-react";
import { toast } from "sonner";
import { systemService } from "@/services/rag.service";
import { API_BASE_URL, extractApiError } from "@/services/api";
import { useAuth } from "@/context/AuthContext";
import { AuthBanner, ErrorBanner, PageHeader } from "@/components/common/StatusStates";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Input,
} from "@/components/ui/primitives";

const settingsSchema = z.object({
  apiBaseUrl: z.string().url("Must be a valid HTTP(S) URL"),
  geminiModel: z.string().min(1, "Model name is required"),
  rateLimitRequests: z.coerce.number().int().min(1).max(10000),
  geminiTimeoutSeconds: z.coerce.number().min(1).max(300),
  geminiMaxRetries: z.coerce.number().int().min(0).max(10),
});

type SettingsFormValues = z.infer<typeof settingsSchema>;

export default function Settings() {
  const { isAuthenticated, setAuthModalOpen } = useAuth();
  const settingsQuery = useQuery({
    queryKey: ["backend-settings"],
    queryFn: systemService.settings,
    enabled: isAuthenticated,
    retry: 0,
  });

  const {
    register,
    handleSubmit,
    reset,
    formState: { errors },
  } = useForm<SettingsFormValues>({
    resolver: zodResolver(settingsSchema),
    defaultValues: {
      apiBaseUrl: API_BASE_URL,
      geminiModel: "gemini-3.5-flash-lite",
      rateLimitRequests: 60,
      geminiTimeoutSeconds: 30,
      geminiMaxRetries: 3,
    },
  });

  useEffect(() => {
    const s = settingsQuery.data;
    if (!s) return;
    reset({
      apiBaseUrl: API_BASE_URL,
      geminiModel: String(s.gemini_model ?? "gemini-3.5-flash-lite"),
      rateLimitRequests: Number(s.rate_limit_requests ?? 60),
      geminiTimeoutSeconds: Number(s.gemini_timeout_seconds ?? 30),
      geminiMaxRetries: Number(s.gemini_max_retries ?? 3),
    });
  }, [settingsQuery.data, reset]);

  const onSubmit = (values: SettingsFormValues) => {
    toast.success(
      `Validated configuration for ${values.geminiModel}. Backend env vars are managed server-side (.env / Azure Key Vault).`
    );
  };

  const backend = settingsQuery.data;

  return (
    <div>
      <PageHeader
        title="Admin Settings"
        description="Inspect live non-secret backend configuration and validate runtime parameters."
        actions={
          <>
            <Button variant="outline" size="sm" onClick={() => setAuthModalOpen(true)}>
              <KeyRound className="h-3.5 w-3.5" />
              Session API Key
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => settingsQuery.refetch()}
              disabled={!isAuthenticated}
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Reload
            </Button>
          </>
        }
      />

      <AuthBanner />
      {settingsQuery.isError && <ErrorBanner message={extractApiError(settingsQuery.error)} />}

      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>Runtime & Resilience Configuration</CardTitle>
            <CardDescription>
              Validated with Zod + React Hook Form. Secrets are never fetched or displayed.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleSubmit(onSubmit)} className="space-y-4">
              <div className="space-y-1.5">
                <label className="text-xs font-medium">API Base URL (VITE_API_BASE_URL)</label>
                <Input {...register("apiBaseUrl")} />
                {errors.apiBaseUrl && (
                  <p className="text-[11px] text-rose-400">{errors.apiBaseUrl.message}</p>
                )}
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <label className="text-xs font-medium">Gemini Generation Model</label>
                  <Input {...register("geminiModel")} />
                  {errors.geminiModel && (
                    <p className="text-[11px] text-rose-400">{errors.geminiModel.message}</p>
                  )}
                </div>
                <div className="space-y-1.5">
                  <label className="text-xs font-medium">Rate Limit (req / window)</label>
                  <Input type="number" {...register("rateLimitRequests")} />
                  {errors.rateLimitRequests && (
                    <p className="text-[11px] text-rose-400">{errors.rateLimitRequests.message}</p>
                  )}
                </div>
                <div className="space-y-1.5">
                  <label className="text-xs font-medium">Gemini Timeout (s)</label>
                  <Input type="number" {...register("geminiTimeoutSeconds")} />
                </div>
                <div className="space-y-1.5">
                  <label className="text-xs font-medium">Max Retries</label>
                  <Input type="number" {...register("geminiMaxRetries")} />
                </div>
              </div>

              <div className="flex items-center justify-between pt-2">
                <span className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                  <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
                  Server-side secrets managed via .env / Key Vault
                </span>
                <Button type="submit" size="sm">
                  <Save className="h-3.5 w-3.5" />
                  Validate Settings
                </Button>
              </div>
            </form>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Feature Flags</CardTitle>
            <CardDescription>Live flags reported by GET /api/v2/settings</CardDescription>
          </CardHeader>
          <CardContent className="space-y-2.5 text-xs">
            {[
              ["Observability DB", backend?.observability_enabled],
              ["OpenTelemetry", backend?.otel_enabled],
              ["Prometheus /metrics", backend?.prometheus_enabled],
              ["Azure Monitor", backend?.azure_monitor_enabled],
            ].map(([label, enabled]) => (
              <div
                key={String(label)}
                className="flex items-center justify-between rounded-lg border border-border px-3 py-2"
              >
                <span className="text-muted-foreground">{String(label)}</span>
                <Badge tone={enabled ? "success" : "neutral"}>
                  {backend ? (enabled ? "Enabled" : "Disabled") : "—"}
                </Badge>
              </div>
            ))}
            <div className="rounded-lg border border-border bg-secondary/35 p-3 text-[11px] text-muted-foreground">
              Collection: <code className="text-foreground">{String(backend?.collection_name ?? "—")}</code>
              <br />
              Embedding: <code className="text-foreground">{String(backend?.gemini_embedding_model ?? "—")}</code>
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
