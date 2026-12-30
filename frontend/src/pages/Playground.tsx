import { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  Bot,
  Check,
  Copy,
  FileText,
  Loader2,
  Plus,
  RotateCcw,
  Send,
  ThumbsDown,
  ThumbsUp,
  User,
} from "lucide-react";
import { toast } from "sonner";
import { chatService } from "@/services/rag.service";
import { extractApiError } from "@/services/api";
import type { SourceItem } from "@/types/api";
import { AuthBanner, PageHeader } from "@/components/common/StatusStates";
import { Badge, Button, Card, CardContent, CardHeader, CardTitle, Input } from "@/components/ui/primitives";
import { formatMs } from "@/utils/cn";

type RagMode = "standard" | "advanced" | "agentic" | "multi-agent" | "graphrag";

interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  mode?: RagMode;
  requestId?: string;
  sources?: SourceItem[];
  citations?: string[];
  latencyMs?: number;
  feedback?: "up" | "down";
  note?: string;
}

const MODE_LABELS: Record<RagMode, string> = {
  standard: "Standard RAG",
  advanced: "Advanced RAG (Hybrid + Rerank)",
  agentic: "Agentic RAG (LangGraph)",
  "multi-agent": "Multi-Agent RAG",
  graphrag: "GraphRAG (Backend Chat)",
};

export default function Playground() {
  const [mode, setMode] = useState<RagMode>("advanced");
  const [topK, setTopK] = useState(3);
  const [input, setInput] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [selectedSources, setSelectedSources] = useState<SourceItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [sessionId, setSessionId] = useState(() => `ui-${Date.now()}`);

  const sendQuestion = async (questionText: string) => {
    const q = questionText.trim();
    if (!q || loading) return;

    const userMsg: ChatMessage = { id: `u-${Date.now()}`, role: "user", content: q };
    setMessages((prev) => [...prev, userMsg]);
    setInput("");
    setLoading(true);

    try {
      let assistantMsg: ChatMessage;

      if (mode === "agentic") {
        const res = await chatService.agenticQuery({
          question: q,
          top_k: topK,
          max_iterations: 2,
          thread_id: sessionId,
        });
        assistantMsg = {
          id: `a-${Date.now()}`,
          role: "assistant",
          content: res.answer,
          mode,
          note: `Verified: ${res.verified ? "Yes" : "No"} · Grounding: ${res.grounding_score.toFixed(2)} · Iterations: ${res.iterations}`,
        };
        setSelectedSources([]);
      } else if (mode === "multi-agent") {
        const res = await chatService.multiAgentQuery({ question: q, top_k: topK });
        assistantMsg = {
          id: `a-${Date.now()}`,
          role: "assistant",
          content: res.answer,
          mode,
          note: `Plan steps: ${res.plan.length} · Agents: ${Object.keys(res.agent_timings_ms).join(", ")}`,
        };
        setSelectedSources([]);
      } else if (mode === "standard") {
        const res = await chatService.query({
          question: q,
          top_k: topK,
          use_hybrid: false,
          use_reranker: false,
        });
        assistantMsg = {
          id: `a-${Date.now()}`,
          role: "assistant",
          content: res.answer,
          mode,
          requestId: res.request_id,
          sources: res.sources,
          citations: res.source_citations,
          latencyMs: res.total_latency_ms,
        };
        setSelectedSources(res.sources);
      } else {
        const history = messages.map((m) => ({ role: m.role, content: m.content }));
        const res = await chatService.chat({
          question: q,
          history,
          session_id: sessionId,
          top_k: topK,
        });
        assistantMsg = {
          id: `a-${Date.now()}`,
          role: "assistant",
          content: res.answer,
          mode,
          requestId: res.request_id,
          sources: res.sources,
          citations: res.source_citations,
          latencyMs: res.total_latency_ms,
          note:
            mode === "graphrag"
              ? "Served via /api/v1/chat (GraphRAG backend endpoint is standalone module)"
              : undefined,
        };
        setSelectedSources(res.sources);
      }

      setMessages((prev) => [...prev, assistantMsg]);
    } catch (err) {
      const msg = extractApiError(err);
      toast.error(msg);
      setMessages((prev) => [
        ...prev,
        {
          id: `err-${Date.now()}`,
          role: "assistant",
          content: `**Request failed:** ${msg}`,
          mode,
        },
      ]);
    } finally {
      setLoading(false);
    }
  };

  const handleFeedback = async (msg: ChatMessage, helpful: boolean) => {
    if (!msg.requestId) {
      toast.info("Feedback requires a /api/v1 request ID");
      return;
    }
    try {
      await chatService.feedback({
        request_id: msg.requestId,
        rating: helpful ? 5 : 2,
        helpful,
      });
      setMessages((prev) =>
        prev.map((m) => (m.id === msg.id ? { ...m, feedback: helpful ? "up" : "down" } : m))
      );
      toast.success("Feedback recorded");
    } catch (err) {
      toast.error(extractApiError(err));
    }
  };

  const copyAnswer = async (id: string, text: string) => {
    await navigator.clipboard.writeText(text);
    setCopiedId(id);
    setTimeout(() => setCopiedId(null), 1500);
  };

  const lastUserQuestion = [...messages].reverse().find((m) => m.role === "user")?.content;

  return (
    <div className="flex flex-col">
      <PageHeader
        title="AI Playground"
        description="Test live RAG answers, citations, hybrid retrieval, agentic verification, and multi-agent workflows."
        actions={
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              setMessages([]);
              setSelectedSources([]);
              setSessionId(`ui-${Date.now()}`);
            }}
          >
            <Plus className="h-3.5 w-3.5" />
            New Conversation
          </Button>
        }
      />

      <AuthBanner />

      <div className="grid gap-4 lg:grid-cols-4">
        <Card className="flex h-[68vh] flex-col lg:col-span-3">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-2.5">
            <div className="flex items-center gap-2">
              <label htmlFor="rag-mode-select" className="text-xs text-muted-foreground">
                Mode
              </label>
              <select
                id="rag-mode-select"
                value={mode}
                onChange={(e) => setMode(e.target.value as RagMode)}
                className="h-8 rounded-md border border-input bg-background px-2 text-xs focus:outline-none focus:ring-2 focus:ring-ring"
              >
                {Object.entries(MODE_LABELS).map(([key, label]) => (
                  <option key={key} value={key}>
                    {label}
                  </option>
                ))}
              </select>
            </div>
            <div className="flex items-center gap-3 text-xs">
              <label htmlFor="top-k-range" className="text-muted-foreground">
                Top-K: <span className="font-mono text-foreground">{topK}</span>
              </label>
              <input
                id="top-k-range"
                type="range"
                min={1}
                max={8}
                value={topK}
                onChange={(e) => setTopK(Number(e.target.value))}
                className="w-24 accent-indigo-500"
              />
            </div>
          </div>

          <div className="flex-1 space-y-4 overflow-y-auto p-4">
            {messages.length === 0 && (
              <div className="flex h-full flex-col items-center justify-center text-center">
                <div className="mb-3 flex h-11 w-11 items-center justify-center rounded-xl bg-primary/15 text-primary">
                  <Bot className="h-5 w-5" />
                </div>
                <h3 className="text-sm font-semibold">Ask your knowledge base</h3>
                <p className="mt-1 max-w-md text-xs text-muted-foreground">
                  Every prompt calls the live FastAPI backend. No mock or cached demo answers.
                </p>
                <div className="mt-4 flex flex-wrap justify-center gap-2">
                  {[
                    "How many annual paid leave days are employees entitled to?",
                    "What is the remote work policy?",
                    "What is the annual learning allowance?",
                  ].map((sample) => (
                    <button
                      key={sample}
                      type="button"
                      onClick={() => sendQuestion(sample)}
                      className="rounded-lg border border-border bg-secondary/50 px-3 py-1.5 text-xs hover:border-primary/40 hover:bg-accent"
                    >
                      {sample}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {messages.map((msg) => (
              <div
                key={msg.id}
                className={`flex gap-3 ${msg.role === "user" ? "justify-end" : "justify-start"}`}
              >
                {msg.role === "assistant" && (
                  <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-primary/15 text-primary">
                    <Bot className="h-4 w-4" />
                  </div>
                )}
                <div
                  className={`max-w-[82%] rounded-xl border px-4 py-3 text-sm ${
                    msg.role === "user"
                      ? "border-primary/30 bg-primary/15 text-foreground"
                      : "border-border bg-secondary/35 text-foreground"
                  }`}
                >
                  <div className="prose prose-sm dark:prose-invert max-w-none break-words">
                    <ReactMarkdown remarkPlugins={[remarkGfm]}>{msg.content}</ReactMarkdown>
                  </div>

                  {msg.role === "assistant" && (
                    <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-border/60 pt-2 text-[11px] text-muted-foreground">
                      <div className="flex flex-wrap items-center gap-2">
                        {msg.mode && <Badge tone="info">{msg.mode}</Badge>}
                        {msg.latencyMs != null && <span>{formatMs(msg.latencyMs)}</span>}
                        {msg.note && <span className="truncate">{msg.note}</span>}
                      </div>
                      <div className="flex items-center gap-1">
                        <button
                          type="button"
                          onClick={() => copyAnswer(msg.id, msg.content)}
                          className="rounded p-1 hover:bg-accent"
                          aria-label="Copy answer"
                        >
                          {copiedId === msg.id ? (
                            <Check className="h-3.5 w-3.5 text-emerald-400" />
                          ) : (
                            <Copy className="h-3.5 w-3.5" />
                          )}
                        </button>
                        {lastUserQuestion && (
                          <button
                            type="button"
                            onClick={() => sendQuestion(lastUserQuestion)}
                            className="rounded p-1 hover:bg-accent"
                            aria-label="Regenerate answer"
                          >
                            <RotateCcw className="h-3.5 w-3.5" />
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => handleFeedback(msg, true)}
                          className={`rounded p-1 hover:bg-accent ${msg.feedback === "up" ? "text-emerald-400" : ""}`}
                          aria-label="Helpful answer"
                        >
                          <ThumbsUp className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => handleFeedback(msg, false)}
                          className={`rounded p-1 hover:bg-accent ${msg.feedback === "down" ? "text-rose-400" : ""}`}
                          aria-label="Unhelpful answer"
                        >
                          <ThumbsDown className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  )}
                </div>
                {msg.role === "user" && (
                  <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-secondary text-muted-foreground">
                    <User className="h-4 w-4" />
                  </div>
                )}
              </div>
            ))}

            {loading && (
              <div className="flex items-center gap-2 text-xs text-muted-foreground">
                <Loader2 className="h-4 w-4 animate-spin text-primary" />
                Running {MODE_LABELS[mode]} against FastAPI...
              </div>
            )}
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              sendQuestion(input);
            }}
            className="flex items-center gap-2 border-t border-border p-3"
          >
            <Input
              placeholder="Ask a question about your indexed documents... (Enter to send)"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              disabled={loading}
            />
            <Button type="submit" disabled={loading || !input.trim()}>
              <Send className="h-4 w-4" />
              Send
            </Button>
          </form>
        </Card>

        <Card className="flex h-[68vh] flex-col">
          <CardHeader className="border-b border-border pb-3">
            <CardTitle className="flex items-center gap-2">
              <FileText className="h-4 w-4 text-primary" />
              Source Citations
            </CardTitle>
          </CardHeader>
          <CardContent className="flex-1 space-y-3 overflow-y-auto p-3">
            {selectedSources.length === 0 ? (
              <p className="py-8 text-center text-xs text-muted-foreground">
                Retrieved chunks, section names, and rerank scores appear here after a query.
              </p>
            ) : (
              selectedSources.map((src, idx) => (
                <div
                  key={`${src.document}-${src.page}-${idx}`}
                  className="rounded-lg border border-border bg-secondary/35 p-3 text-xs"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate font-medium">{src.document}</span>
                    <Badge tone="neutral">p.{src.page}</Badge>
                  </div>
                  <div className="mt-1 text-[11px] text-primary">{src.section}</div>
                  <p className="mt-2 line-clamp-4 text-[11px] text-muted-foreground">{src.snippet}</p>
                  <div className="mt-2 flex flex-wrap gap-1.5 text-[10px] text-muted-foreground">
                    {src.rerank_score != null && (
                      <span>Rerank: {src.rerank_score.toFixed(3)}</span>
                    )}
                    {src.rrf_score != null && <span>RRF: {src.rrf_score.toFixed(3)}</span>}
                  </div>
                </div>
              ))
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
