import { useMemo, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  Bell,
  ChevronRight,
  KeyRound,
  Menu,
  Moon,
  Search,
  Sun,
  User,
} from "lucide-react";
import { systemService } from "@/services/rag.service";
import { useAuth } from "@/context/AuthContext";
import { useTheme } from "@/context/ThemeContext";
import { NAV_ITEMS } from "./Sidebar";
import { Badge, Button, Input } from "@/components/ui/primitives";

export function Topbar({ onOpenMobile }: { onOpenMobile: () => void }) {
  const location = useLocation();
  const navigate = useNavigate();
  const { theme, toggleTheme } = useTheme();
  const { isAuthenticated, setAuthModalOpen, clearAuth } = useAuth();
  const [search, setSearch] = useState("");
  const [searchOpen, setSearchOpen] = useState(false);
  const [notifOpen, setNotifOpen] = useState(false);
  const [profileOpen, setProfileOpen] = useState(false);

  const healthQuery = useQuery({
    queryKey: ["system-health"],
    queryFn: systemService.health,
    refetchInterval: 30000,
    retry: 0,
  });

  const activeNav = NAV_ITEMS.find((item) =>
    item.to === "/" ? location.pathname === "/" : location.pathname.startsWith(item.to)
  );

  const matches = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return NAV_ITEMS;
    return NAV_ITEMS.filter((item) => item.label.toLowerCase().includes(q));
  }, [search]);

  const apiHealthy = healthQuery.data?.status === "ok" || healthQuery.data?.status === "healthy";

  return (
    <header className="sticky top-0 z-20 flex h-16 items-center justify-between gap-4 border-b border-border bg-background/85 px-4 backdrop-blur-md lg:px-6">
      <div className="flex items-center gap-3">
        <Button
          variant="ghost"
          size="icon"
          className="lg:hidden"
          onClick={onOpenMobile}
          aria-label="Open navigation menu"
        >
          <Menu className="h-5 w-5" />
        </Button>

        <nav className="flex items-center gap-1.5 text-xs text-muted-foreground" aria-label="Breadcrumb">
          <span className="hidden sm:inline">RAG Intelligence</span>
          <ChevronRight className="hidden h-3.5 w-3.5 sm:inline" />
          <span className="font-medium text-foreground">{activeNav?.label ?? "Dashboard"}</span>
        </nav>
      </div>

      <div className="relative hidden max-w-xs flex-1 md:block">
        <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
        <Input
          placeholder="Jump to page..."
          className="h-9 pl-8 text-xs"
          value={search}
          onFocus={() => setSearchOpen(true)}
          onBlur={() => setTimeout(() => setSearchOpen(false), 150)}
          onChange={(e) => setSearch(e.target.value)}
        />
        {searchOpen && (
          <div className="absolute left-0 right-0 top-10 z-30 rounded-lg border border-border bg-card p-1 shadow-xl">
            {matches.length === 0 ? (
              <div className="px-3 py-2 text-xs text-muted-foreground">No matching views</div>
            ) : (
              matches.map((item) => {
                const Icon = item.icon;
                return (
                  <button
                    key={item.to}
                    type="button"
                    className="flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-xs hover:bg-accent"
                    onMouseDown={() => {
                      navigate(item.to);
                      setSearch("");
                      setSearchOpen(false);
                    }}
                  >
                    <Icon className="h-3.5 w-3.5 text-muted-foreground" />
                    <span>{item.label}</span>
                  </button>
                );
              })
            )}
          </div>
        )}
      </div>

      <div className="flex items-center gap-2">
        <Badge tone={apiHealthy ? "success" : "danger"} className="hidden sm:inline-flex">
          <span
            className={`h-1.5 w-1.5 rounded-full ${apiHealthy ? "bg-emerald-400" : "bg-rose-400"}`}
          />
          {healthQuery.isLoading ? "Checking API" : apiHealthy ? "API Online" : "API Offline"}
        </Badge>

        <Button
          variant={isAuthenticated ? "outline" : "default"}
          size="sm"
          onClick={() => setAuthModalOpen(true)}
          className="hidden sm:inline-flex"
        >
          <KeyRound className="h-3.5 w-3.5" />
          {isAuthenticated ? "API Key Active" : "Connect API"}
        </Button>

        <div className="relative">
          <Button
            variant="ghost"
            size="icon"
            onClick={() => {
              setNotifOpen((prev) => !prev);
              setProfileOpen(false);
            }}
            aria-label="Notifications"
          >
            <Bell className="h-4 w-4" />
          </Button>
          {notifOpen && (
            <div className="absolute right-0 top-11 z-30 w-72 rounded-xl border border-border bg-card p-3 shadow-xl">
              <div className="text-xs font-semibold">System Notifications</div>
              <div className="mt-2 space-y-2 text-xs text-muted-foreground">
                {!apiHealthy && !healthQuery.isLoading ? (
                  <p className="rounded-lg border border-rose-500/20 bg-rose-500/10 p-2 text-rose-400">
                    FastAPI backend is unreachable at the configured API URL.
                  </p>
                ) : !isAuthenticated ? (
                  <p className="rounded-lg border border-amber-500/20 bg-amber-500/10 p-2 text-amber-400">
                    Enter your session API key to unlock protected metrics and chat endpoints.
                  </p>
                ) : (
                  <p className="py-2 text-center">No active alerts.</p>
                )}
              </div>
            </div>
          )}
        </div>

        <Button
          variant="ghost"
          size="icon"
          onClick={toggleTheme}
          aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} mode`}
        >
          {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
        </Button>

        <div className="relative">
          <Button
            variant="outline"
            size="icon"
            className="rounded-full"
            onClick={() => {
              setProfileOpen((prev) => !prev);
              setNotifOpen(false);
            }}
            aria-label="User profile menu"
          >
            <User className="h-4 w-4" />
          </Button>
          {profileOpen && (
            <div className="absolute right-0 top-11 z-30 w-52 rounded-xl border border-border bg-card p-1.5 shadow-xl">
              <div className="border-b border-border px-2.5 py-2">
                <div className="text-xs font-semibold">Platform Operator</div>
                <div className="text-[11px] text-muted-foreground">
                  {isAuthenticated ? "Session key attached" : "Unauthenticated"}
                </div>
              </div>
              <button
                type="button"
                className="mt-1 w-full rounded-md px-2.5 py-1.5 text-left text-xs hover:bg-accent"
                onClick={() => {
                  setProfileOpen(false);
                  setAuthModalOpen(true);
                }}
              >
                Manage Session API Key
              </button>
              <button
                type="button"
                className="w-full rounded-md px-2.5 py-1.5 text-left text-xs hover:bg-accent"
                onClick={() => {
                  setProfileOpen(false);
                  navigate("/settings");
                }}
              >
                Admin Settings
              </button>
              {isAuthenticated && (
                <button
                  type="button"
                  className="w-full rounded-md px-2.5 py-1.5 text-left text-xs text-rose-400 hover:bg-rose-500/10"
                  onClick={() => {
                    clearAuth();
                    setProfileOpen(false);
                  }}
                >
                  Clear Session Key
                </button>
              )}
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
