import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { AppProviders } from "@/app/providers";
import { AppShell } from "@/components/layout/AppShell";
import Overview from "@/pages/Overview";
import SecurityCenter from "@/pages/SecurityCenter";

vi.mock("@/services/rag.service", () => ({
  systemService: {
    health: vi.fn().mockResolvedValue({
      status: "ok",
      service: "rag-api",
      version: "1.0.0",
      timestamp_utc: "2026-01-01T00:00:00Z",
    }),
    ready: vi.fn().mockResolvedValue({
      status: "ready",
      collection_name: "employee_handbook",
      chroma_path: "data/chroma_db",
      total_chunks: 10,
      unique_chunks: 10,
      duplicate_chunks: 0,
      google_api_key_configured: true,
      rag_api_auth_configured: true,
      details: null,
    }),
    metrics: vi.fn().mockResolvedValue(""),
    settings: vi.fn().mockResolvedValue({}),
    collections: vi.fn().mockResolvedValue({ collections: [] }),
    cacheStats: vi.fn().mockResolvedValue({ entries: 0, hits: 0, misses: 0, hit_rate: 0, backend: "memory" }),
  },
  analyticsService: {
    observability: vi.fn(),
    traceSpans: vi.fn(),
    slos: vi.fn(),
    models: vi.fn(),
    securityOverview: vi.fn(),
    checkGuardrails: vi.fn(),
    runRedTeam: vi.fn(),
  },
  evaluationService: { history: vi.fn(), latest: vi.fn() },
  documentsService: { list: vi.fn(), upload: vi.fn(), remove: vi.fn() },
  chatService: { query: vi.fn(), chat: vi.fn(), agenticQuery: vi.fn(), multiAgentQuery: vi.fn(), feedback: vi.fn() },
}));

describe("RAG Intelligence enterprise shell", () => {
  it("renders branding and all 10 sidebar navigation items", async () => {
    render(
      <AppProviders>
        <MemoryRouter initialEntries={["/"]}>
          <Routes>
            <Route path="/" element={<AppShell />}>
              <Route index element={<Overview />} />
              <Route path="security" element={<SecurityCenter />} />
            </Route>
          </Routes>
        </MemoryRouter>
      </AppProviders>
    );

    expect(screen.getAllByText("RAG Intelligence").length).toBeGreaterThanOrEqual(1);
    for (const label of [
      "Overview",
      "AI Playground",
      "Knowledge Base",
      "RAG Evaluation",
      "Agent Studio",
      "Model Registry",
      "Analytics & Cost",
      "Observability",
      "Security Center",
      "Admin Settings",
    ]) {
      expect(screen.getByRole("link", { name: label })).toBeInTheDocument();
    }
    expect(await screen.findByText("Welcome to RAG Intelligence")).toBeInTheDocument();
  });

  it("navigates to Security Center and opens the API key modal", async () => {
    const user = userEvent.setup();
    render(
      <AppProviders>
        <MemoryRouter initialEntries={["/"]}>
          <Routes>
            <Route path="/" element={<AppShell />}>
              <Route index element={<Overview />} />
              <Route path="security" element={<SecurityCenter />} />
            </Route>
          </Routes>
        </MemoryRouter>
      </AppProviders>
    );

    await user.click(screen.getByRole("link", { name: "Security Center" }));
    expect(await screen.findByRole("heading", { name: "Security Center" })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Connect API" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });
});
