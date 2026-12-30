import React, { useState } from "react";
import { KeyRound, ShieldCheck, X } from "lucide-react";
import { toast } from "sonner";
import { useAuth } from "@/context/AuthContext";
import { Button, Input } from "@/components/ui/primitives";

export function AuthModal() {
  const { authModalOpen, setAuthModalOpen, apiKey, setApiKey, clearAuth, isAuthenticated } =
    useAuth();
  const [draftKey, setDraftKey] = useState(apiKey);

  if (!authModalOpen) return null;

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!draftKey.trim()) {
      clearAuth();
      toast.info("Session API key cleared");
      setAuthModalOpen(false);
      return;
    }
    setApiKey(draftKey.trim());
    toast.success("API key saved in memory for this tab");
    setAuthModalOpen(false);
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-labelledby="auth-modal-title"
    >
      <div className="w-full max-w-md rounded-xl border border-border bg-card p-6 shadow-2xl">
        <div className="flex items-start justify-between gap-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-primary/15 text-primary">
              <KeyRound className="h-4 w-4" />
            </div>
            <div>
              <h2 id="auth-modal-title" className="text-sm font-semibold">
                Connect Backend API Key
              </h2>
              <p className="text-xs text-muted-foreground">
                Required for protected <code>/api/v1/*</code> and <code>/api/v2/*</code> routes
              </p>
            </div>
          </div>
          <Button
            variant="ghost"
            size="icon"
            className="h-7 w-7"
            onClick={() => setAuthModalOpen(false)}
            aria-label="Close authentication modal"
          >
            <X className="h-4 w-4" />
          </Button>
        </div>

        <form onSubmit={handleSubmit} className="mt-5 space-y-4">
          <div className="space-y-1.5">
            <label htmlFor="rag-api-key-input" className="text-xs font-medium">
              RAG_API_KEY (sent via <code>X-API-Key</code>)
            </label>
            <Input
              id="rag-api-key-input"
              type="password"
              autoComplete="off"
              placeholder="Enter backend API key..."
              value={draftKey}
              onChange={(e) => setDraftKey(e.target.value)}
            />
          </div>

          <div className="flex items-start gap-2 rounded-lg border border-border bg-secondary/40 p-3 text-[11px] text-muted-foreground">
            <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
            <span>
              Security guarantee: Your key is stored strictly in React memory for this browser tab.
              It is never hardcoded, logged, or saved to <code>localStorage</code> /{" "}
              <code>sessionStorage</code>.
            </span>
          </div>

          <div className="flex items-center justify-between pt-1">
            {isAuthenticated ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => {
                  setDraftKey("");
                  clearAuth();
                  toast.info("Disconnected API key");
                  setAuthModalOpen(false);
                }}
              >
                Disconnect
              </Button>
            ) : (
              <span />
            )}
            <div className="flex gap-2">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => setAuthModalOpen(false)}
              >
                Cancel
              </Button>
              <Button type="submit" size="sm">
                Save to Session
              </Button>
            </div>
          </div>
        </form>
      </div>
    </div>
  );
}
