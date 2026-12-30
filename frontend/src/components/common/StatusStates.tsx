import React from "react";
import { AlertTriangle, KeyRound, RefreshCw } from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import { Button, Card, CardContent } from "@/components/ui/primitives";
import { cn } from "@/utils/cn";

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: string;
  description: string;
  actions?: React.ReactNode;
}) {
  return (
    <div className="mb-6 flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
        <p className="mt-0.5 text-xs text-muted-foreground">{description}</p>
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function KpiCard({
  label,
  value,
  hint,
  icon: Icon,
  tone = "default",
}: {
  label: string;
  value: string;
  hint?: string;
  icon: React.ComponentType<{ className?: string }>;
  tone?: "default" | "success" | "warning" | "danger" | "info";
}) {
  const accent: Record<string, string> = {
    default: "text-muted-foreground bg-secondary",
    success: "text-emerald-400 bg-emerald-500/10",
    warning: "text-amber-400 bg-amber-500/10",
    danger: "text-rose-400 bg-rose-500/10",
    info: "text-indigo-400 bg-indigo-500/10",
  };
  return (
    <Card className="hover:border-primary/30">
      <CardContent className="p-4">
        <div className="flex items-start justify-between gap-2">
          <span className="text-xs font-medium text-muted-foreground">{label}</span>
          <div className={cn("flex h-7 w-7 items-center justify-center rounded-md", accent[tone])}>
            <Icon className="h-3.5 w-3.5" />
          </div>
        </div>
        <div className="mt-2 text-2xl font-semibold tracking-tight tabular-nums">{value}</div>
        {hint && <p className="mt-1 text-[11px] text-muted-foreground">{hint}</p>}
      </CardContent>
    </Card>
  );
}

export function AuthBanner() {
  const { isAuthenticated, setAuthModalOpen } = useAuth();
  if (isAuthenticated) return null;
  return (
    <div className="mb-5 flex flex-col justify-between gap-3 rounded-xl border border-indigo-500/25 bg-indigo-500/10 p-4 sm:flex-row sm:items-center">
      <div className="flex items-start gap-2.5">
        <KeyRound className="mt-0.5 h-4 w-4 shrink-0 text-indigo-400" />
        <div>
          <div className="text-xs font-semibold text-foreground">
            API authentication required for live backend telemetry
          </div>
          <p className="mt-0.5 text-[11px] text-muted-foreground">
            Enter your <code>RAG_API_KEY</code> to query protected <code>/api/v1/*</code> and{" "}
            <code>/api/v2/*</code> routes. Stored strictly in memory.
          </p>
        </div>
      </div>
      <Button size="sm" onClick={() => setAuthModalOpen(true)}>
        Connect API Key
      </Button>
    </div>
  );
}

export function ErrorBanner({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div className="mb-4 flex items-center justify-between gap-3 rounded-xl border border-rose-500/25 bg-rose-500/10 px-4 py-3 text-xs text-rose-300">
      <div className="flex items-center gap-2">
        <AlertTriangle className="h-4 w-4 shrink-0 text-rose-400" />
        <span>{message}</span>
      </div>
      {onRetry && (
        <Button variant="outline" size="sm" onClick={onRetry}>
          <RefreshCw className="h-3.5 w-3.5" />
          Retry
        </Button>
      )}
    </div>
  );
}
