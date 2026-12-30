import { describe, expect, it } from "vitest";
import { clearSessionAuth, extractApiError, getSessionApiKey, setSessionApiKey } from "@/services/api";

describe("API client security & error handling", () => {
  it("stores API key strictly in memory and never in localStorage", () => {
    clearSessionAuth();
    expect(getSessionApiKey()).toBe("");
    setSessionApiKey("test-secret-key");
    expect(getSessionApiKey()).toBe("test-secret-key");
    expect(window.localStorage.length).toBe(0);
    clearSessionAuth();
    expect(getSessionApiKey()).toBe("");
  });

  it("extracts readable error messages from generic errors", () => {
    expect(extractApiError(new Error("Network down"))).toBe("Network down");
    expect(extractApiError("boom")).toBe("An unexpected error occurred.");
  });
});
