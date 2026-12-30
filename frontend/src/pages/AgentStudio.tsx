import React, { useState } from "react";
import { ArrowRight, Bot, CheckCircle2, Loader2, Play } from "lucide-react";
import { toast } from "sonner";
import { chatService } from "@/services/rag.service";
import { extractApiError } from "@/services/api";
import { AuthBanner, PageHeader } from "@/components/common/StatusStates";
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
import { formatMs } from "@/utils/cn";

const WORKFLOW_NODES = [
  { id: "planner", label: "Planner", role: "Task decomposition" },
  { id: "query_analyzer", label: "Query Analyzer", role: "Intent & safety check" },
  { id: "retriever", label: "Retriever", role: "Hybrid BM25 + Dense" },
  { id: "research", label: "Research Agent", role: "Cross-source lookup" },
  { id: "analysis", label: "Analysis Agent", role: "Fact synthesis" },
  { id: "evaluator", label: "Evaluator", role: "Grounding verification" },
  { id: "response", label: "Response Agent", role: "Cited answer output" },
];

export default function AgentStudio() {
  const [question, setQuestion] = useState("What is the remote work and annual leave policy?");
  const [mode, setMode] = useState<"agentic" | "multi-agent">("agentic");
  const [running, setRunning] = useState(false);
  const [answer, setAnswer] = useState<string | null>(null);
  const [trace, setTrace] = useState<
    Array<{ node: string; iteration: number; duration_ms: number; detail: string }>
  >([]);
  const [agentTimings, setAgentTimings] = useState<Record<string, number>>({});
  const [meta, setMeta] = useState<string>("");

  const runWorkflow = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!question.trim() || running) return;
    setRunning(true);
    setAnswer(null);
    setTrace([]);
    setAgentTimings({});
    setMeta("");

    try {
      if (mode === "agentic") {
        const res = await chatService.agenticQuery({ question, top_k: 3, max_iterations: 2 });
        setAnswer(res.answer);
        setTrace(res.trace);
        setMeta(
          `Verified: ${res.verified ? "PASS" : "Needs review"} · Grounding: ${res.grounding_score.toFixed(2)} · Iterations: ${res.iterations}`
        );
      } else {
        const res = await chatService.multiAgentQuery({ question, top_k: 3 });
        setAnswer(res.answer);
        setAgentTimings(res.agent_timings_ms);
        setMeta(`Plan steps: ${res.plan.length}`);
      }
      toast.success("Workflow executed");
    } catch (err) {
      toast.error(extractApiError(err));
    } finally {
      setRunning(false);
    }
  };

  return (
    <div>
      <PageHeader
        title="Agent Studio"
        description="Visualize and execute stateful LangGraph Agentic RAG and Multi-Agent workflows."
      />

      <AuthBanner />

      <Card className="mb-6">
        <CardHeader>
          <CardTitle>Workflow Topology</CardTitle>
          <CardDescription>End-to-end execution graph wired to /api/v2/agentic/query and /api/v2/multi-agent/query</CardDescription>
        </CardHeader>
        <CardContent>
          <div className="flex flex-wrap items-center gap-2">
            {WORKFLOW_NODES.map((node, idx) => {
              const timing = agentTimings[node.id];
              const traceHit = trace.find((t) =>
                t.node.toLowerCase().includes(node.id.split("_")[0])
              );
              const active = Boolean(traceHit || timing != null);
              return (
                <React.Fragment key={node.id}>
                  <div
                    className={`min-w-[138px] rounded-xl border p-3 transition-colors ${
                      active
                        ? "border-emerald-500/40 bg-emerald-500/10"
                        : "border-border bg-secondary/40"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-1">
                      <span className="text-xs font-semibold">{node.label}</span>
                      {active ? (
                        <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />
                      ) : (
                        <Bot className="h-3.5 w-3.5 text-muted-foreground" />
                      )}
                    </div>
                    <div className="mt-1 text-[10px] text-muted-foreground">{node.role}</div>
                    {(timing != null || traceHit) && (
                      <Badge tone="success" className="mt-2">
                        {formatMs(timing ?? traceHit?.duration_ms ?? 0)}
                      </Badge>
                    )}
                  </div>
                  {idx < WORKFLOW_NODES.length - 1 && (
                    <ArrowRight className="hidden h-4 w-4 shrink-0 text-muted-foreground sm:block" />
                  )}
                </React.Fragment>
              );
            })}
          </div>
        </CardContent>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Execute Workflow</CardTitle>
            <CardDescription>Runs live against FastAPI backend</CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={runWorkflow} className="space-y-4">
              <div className="flex gap-2">
                <Button
                  type="button"
                  size="sm"
                  variant={mode === "agentic" ? "default" : "outline"}
                  onClick={() => setMode("agentic")}
                >
                  Agentic RAG (LangGraph)
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant={mode === "multi-agent" ? "default" : "outline"}
                  onClick={() => setMode("multi-agent")}
                >
                  Multi-Agent System
                </Button>
              </div>
              <Input
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                placeholder="Enter a complex question..."
              />
              <Button type="submit" disabled={running}>
                {running ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
                {running ? "Executing Workflow..." : "Run Workflow"}
              </Button>
            </form>

            {answer && (
              <div className="mt-5 rounded-xl border border-border bg-secondary/30 p-4 text-xs">
                <div className="mb-1 flex items-center justify-between">
                  <span className="font-semibold">Workflow Result</span>
                  {meta && <Badge tone="info">{meta}</Badge>}
                </div>
                <p className="whitespace-pre-wrap leading-relaxed text-foreground">{answer}</p>
              </div>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Execution Trace</CardTitle>
            <CardDescription>Node timings, iterations, and verification logs</CardDescription>
          </CardHeader>
          <CardContent>
            {trace.length > 0 ? (
              <div className="space-y-2">
                {trace.map((step, i) => (
                  <div
                    key={`${step.node}-${i}`}
                    className="flex items-center justify-between rounded-lg border border-border bg-secondary/30 px-3 py-2 text-xs"
                  >
                    <div>
                      <span className="font-semibold">{step.node}</span>
                      <span className="ml-2 text-muted-foreground">iter #{step.iteration}</span>
                      <div className="text-[11px] text-muted-foreground">{step.detail}</div>
                    </div>
                    <Badge tone="neutral">{formatMs(step.duration_ms)}</Badge>
                  </div>
                ))}
              </div>
            ) : Object.keys(agentTimings).length > 0 ? (
              <div className="space-y-2">
                {Object.entries(agentTimings).map(([agent, ms]) => (
                  <div
                    key={agent}
                    className="flex items-center justify-between rounded-lg border border-border bg-secondary/30 px-3 py-2 text-xs"
                  >
                    <span className="font-medium capitalize">{agent.replace(/_/g, " ")}</span>
                    <Badge tone="success">{formatMs(ms)}</Badge>
                  </div>
                ))}
              </div>
            ) : (
              <p className="py-10 text-center text-xs text-muted-foreground">
                Execute a workflow to inspect real-time agent steps and durations.
              </p>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
