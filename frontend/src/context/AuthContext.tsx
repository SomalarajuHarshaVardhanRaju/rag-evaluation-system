import React, { createContext, useContext, useState } from "react";
import { clearSessionAuth, setSessionApiKey } from "@/services/api";

interface AuthContextValue {
  apiKey: string;
  isAuthenticated: boolean;
  setApiKey: (key: string) => void;
  clearAuth: () => void;
  authModalOpen: boolean;
  setAuthModalOpen: (open: boolean) => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [apiKey, setApiKeyState] = useState("");
  const [authModalOpen, setAuthModalOpen] = useState(false);

  const setApiKey = (key: string) => {
    const trimmed = key.trim();
    setApiKeyState(trimmed);
    setSessionApiKey(trimmed);
  };

  const clearAuth = () => {
    setApiKeyState("");
    clearSessionAuth();
  };

  return (
    <AuthContext.Provider
      value={{
        apiKey,
        isAuthenticated: apiKey.length > 0,
        setApiKey,
        clearAuth,
        authModalOpen,
        setAuthModalOpen,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
