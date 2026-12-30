import { createBrowserRouter, Navigate } from "react-router-dom";
import { AppShell } from "@/components/layout/AppShell";
import Overview from "@/pages/Overview";
import Playground from "@/pages/Playground";
import KnowledgeBase from "@/pages/KnowledgeBase";
import Evaluation from "@/pages/Evaluation";
import AgentStudio from "@/pages/AgentStudio";
import ModelRegistry from "@/pages/ModelRegistry";
import Analytics from "@/pages/Analytics";
import Observability from "@/pages/Observability";
import SecurityCenter from "@/pages/SecurityCenter";
import Settings from "@/pages/Settings";

export const router = createBrowserRouter([
  {
    path: "/",
    element: <AppShell />,
    children: [
      { index: true, element: <Overview /> },
      { path: "playground", element: <Playground /> },
      { path: "knowledge-base", element: <KnowledgeBase /> },
      { path: "evaluation", element: <Evaluation /> },
      { path: "agents", element: <AgentStudio /> },
      { path: "models", element: <ModelRegistry /> },
      { path: "analytics", element: <Analytics /> },
      { path: "observability", element: <Observability /> },
      { path: "security", element: <SecurityCenter /> },
      { path: "settings", element: <Settings /> },
      { path: "*", element: <Navigate to="/" replace /> },
    ],
  },
]);
