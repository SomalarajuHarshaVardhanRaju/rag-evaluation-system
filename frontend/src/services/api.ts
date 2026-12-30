import axios, { AxiosError } from "axios";

// Keep credentials strictly in memory — NEVER in localStorage or hardcoded source.
let inMemoryApiKey = "";
let inMemoryJwtToken = "";

export function setSessionApiKey(key: string) {
  inMemoryApiKey = key.trim();
}

export function getSessionApiKey(): string {
  return inMemoryApiKey;
}

export function setSessionJwt(token: string) {
  inMemoryJwtToken = token.trim();
}

export function clearSessionAuth() {
  inMemoryApiKey = "";
  inMemoryJwtToken = "";
}

export const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000"
).replace(/\/+$/, "");

export const apiClient = axios.create({
  baseURL: API_BASE_URL,
  // 60s headroom accommodates Cloud Run scale-to-zero cold starts
  timeout: 60000,
  headers: {
    "Content-Type": "application/json",
  },
});

apiClient.interceptors.request.use((config) => {
  if (inMemoryJwtToken) {
    config.headers.Authorization = `Bearer ${inMemoryJwtToken}`;
  } else if (inMemoryApiKey) {
    config.headers["X-API-Key"] = inMemoryApiKey;
  }
  return config;
});

apiClient.interceptors.response.use(
  (response) => response,
  async (error: AxiosError) => {
    const config = error.config as (typeof error.config & { _retryCount?: number }) | undefined;
    // Retry safe GET requests once on transient network / 503 errors
    const isSafeGet = config?.method?.toLowerCase() === "get";
    const status = error.response?.status;
    if (
      config &&
      isSafeGet &&
      (status === 503 || status === 502 || !error.response) &&
      (config._retryCount ?? 0) < 1
    ) {
      config._retryCount = (config._retryCount ?? 0) + 1;
      await new Promise((r) => setTimeout(r, 600));
      return apiClient.request(config);
    }
    return Promise.reject(error);
  }
);

export function extractApiError(error: unknown): string {
  if (axios.isAxiosError(error)) {
    const data = error.response?.data as { detail?: string; error?: string } | undefined;
    if (data?.detail) {
      return typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    }
    if (error.response?.status === 401) {
      return "Authentication required. Click 'Connect API Key' in the top bar.";
    }
    if (error.response?.status === 429) {
      return "Rate limit exceeded. Please wait briefly and try again.";
    }
    if (error.code === "ECONNABORTED") {
      return `Request timed out waiting for ${API_BASE_URL}. If deployed on Cloud Run (scale-to-zero), the backend may be waking from a cold start — please retry.`;
    }
    if (!error.response) {
      return `Unable to reach backend at ${API_BASE_URL}. Ensure the API is running and CORS allows this origin.`;
    }
    return `HTTP ${error.response.status}: ${error.message}`;
  }
  if (error instanceof Error) return error.message;
  return "An unexpected error occurred.";
}
