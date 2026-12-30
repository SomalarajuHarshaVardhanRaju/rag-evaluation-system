import { NavLink } from "react-router-dom";
import {
  Activity,
  BarChart3,
  Bot,
  Cpu,
  Database,
  DollarSign,
  LayoutDashboard,
  MessageSquareCode,
  Settings,
  Shield,
  Sparkles,
  X,
} from "lucide-react";
import { cn } from "@/utils/cn";

export const NAV_ITEMS = [
  { to: "/", label: "Overview", icon: LayoutDashboard },
  { to: "/playground", label: "AI Playground", icon: MessageSquareCode },
  { to: "/knowledge-base", label: "Knowledge Base", icon: Database },
  { to: "/evaluation", label: "RAG Evaluation", icon: BarChart3 },
  { to: "/agents", label: "Agent Studio", icon: Bot },
  { to: "/models", label: "Model Registry", icon: Cpu },
  { to: "/analytics", label: "Analytics & Cost", icon: DollarSign },
  { to: "/observability", label: "Observability", icon: Activity },
  { to: "/security", label: "Security Center", icon: Shield },
  { to: "/settings", label: "Admin Settings", icon: Settings },
] as const;

interface SidebarProps {
  mobileOpen: boolean;
  onCloseMobile: () => void;
}

function SidebarContent({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <div className="flex h-full flex-col">
      <div className="flex h-16 items-center justify-between border-b border-border px-4">
        <div className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-indigo-500 to-violet-600 text-white shadow-sm">
            <Sparkles className="h-4 w-4" />
          </div>
          <div className="leading-tight">
            <div className="text-sm font-semibold tracking-tight">RAG Intelligence</div>
            <div className="text-[11px] text-muted-foreground">Enterprise AI Platform</div>
          </div>
        </div>
        {onNavigate && (
          <button
            type="button"
            onClick={onNavigate}
            className="rounded-md p-1 text-muted-foreground hover:bg-accent lg:hidden"
            aria-label="Close navigation menu"
          >
            <X className="h-4 w-4" />
          </button>
        )}
      </div>

      <nav className="flex-1 space-y-0.5 overflow-y-auto px-3 py-4" aria-label="Main navigation">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          return (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.to === "/"}
              onClick={onNavigate}
              className={({ isActive }) =>
                cn(
                  "group flex items-center gap-2.5 rounded-lg px-3 py-2 text-[13px] font-medium transition-colors",
                  isActive
                    ? "bg-primary/12 text-primary border border-primary/20"
                    : "text-muted-foreground hover:bg-accent/70 hover:text-foreground border border-transparent"
                )
              }
            >
              <Icon className="h-4 w-4 shrink-0" />
              <span>{item.label}</span>
            </NavLink>
          );
        })}
      </nav>

      <div className="border-t border-border p-3">
        <div className="rounded-lg border border-border bg-secondary/40 px-3 py-2.5">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-medium text-foreground">Modules 1–50</span>
            <span className="h-2 w-2 rounded-full bg-emerald-400" />
          </div>
          <p className="mt-0.5 text-[10px] text-muted-foreground">
            FastAPI • ChromaDB • LangGraph
          </p>
        </div>
      </div>
    </div>
  );
}

export function Sidebar({ mobileOpen, onCloseMobile }: SidebarProps) {
  return (
    <>
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-60 border-r border-border bg-card lg:block">
        <SidebarContent />
      </aside>

      {mobileOpen && (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div
            className="fixed inset-0 bg-black/60 backdrop-blur-xs"
            onClick={onCloseMobile}
            aria-hidden="true"
          />
          <aside className="relative z-50 w-64 border-r border-border bg-card shadow-2xl">
            <SidebarContent onNavigate={onCloseMobile} />
          </aside>
        </div>
      )}
    </>
  );
}
