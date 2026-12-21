import React from "react";
import axios from "axios";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AuthorizationContext } from "../context/authorizationContext";
import LlmModels, { ModelCatalogWarning } from "./llmModels";

vi.mock("axios", () => ({ default: { get: vi.fn(), post: vi.fn(), patch: vi.fn() } }));
const auth = {};

function show(component: React.ReactNode) {
  return render(<MemoryRouter><AuthorizationContext.Provider value={{
    ...auth, apiUrl: "http://api.test", apiKey: "test-key",
  } as React.ContextType<typeof AuthorizationContext>}>{component}</AuthorizationContext.Provider></MemoryRouter>);
}

beforeEach(() => {
  vi.mocked(axios.get).mockImplementation(async url => ({ data: String(url).endsWith("/alerts") ? {
    alerts: [{ kind: "new", provider: "cloudferro", model_id: "vendor/new", catalog_id: 7 },
      { kind: "retiring", provider: "cloudferro", model_id: "Bielik", deprecation_date: "2026-12-31", days_left: 20 }],
  } : { models: [{ id: 1, model_id: "Bielik", provider: "cloudferro", status: "deprecated", retires_on: "2026-12-31" }] } }));
  vi.mocked(axios.post).mockResolvedValue({ data: {} });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

it("shows the allowlist and alerts, checks now and acknowledges new models", async () => {
  show(<LlmModels />);
  await screen.findByText("Wycofywany");
  expect(screen.getByText(/pozostało dni: 20/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Sprawdź teraz" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("http://api.test/llm_models/catalog/check", {},
    { headers: { "x-api-key": "test-key" } }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Przyjąłem" }).hasAttribute("disabled")).toBe(false));
  fireEvent.click(screen.getByRole("button", { name: "Przyjąłem" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("http://api.test/llm_models/alerts/7/ack", {},
    { headers: { "x-api-key": "test-key" } }));
});

it("lists withdrawn models apart from the allowlist, with both dates", async () => {
  vi.mocked(axios.get).mockImplementation(async url => ({ data: String(url).endsWith("/alerts") ? { alerts: [] } : { models: [
    { id: 1, model_id: "current", provider: "openrouter", status: "active", retires_on: null, added_on: "2026-12-20" },
    { id: 2, model_id: "old", provider: "cloudferro", status: "retired", retires_on: null, added_on: "2025-01-05",
      retired_on: "2026-11-19", note: "Zastąpiony." },
  ] } }));
  show(<LlmModels />);
  await screen.findByText("Zastąpiony.");
  const [offered, retired] = screen.getAllByRole("table");
  expect(offered.textContent).toContain("2026-12-20");
  expect(offered.textContent).not.toContain("old");
  expect(retired.textContent).toContain("2025-01-052026-11-19");
});

it("lists suspended models with the reason and resumes or restores them", async () => {
  vi.mocked(axios.patch).mockResolvedValue({ data: {} });
  vi.mocked(axios.get).mockImplementation(async url => ({ data: String(url).endsWith("/alerts") ? { alerts: [] } : { models: [
    { id: 1, model_id: "current", provider: "openrouter", status: "active", retires_on: null },
    { id: 2, model_id: "paused", provider: "openrouter", status: "suspended", retires_on: null,
      suspended_at: "2026-12-21", suspended_reason: "Puste odpowiedzi" },
    { id: 3, model_id: "old", provider: "cloudferro", status: "retired", retires_on: null, retired_on: "2026-11-19" },
  ] } }));
  show(<LlmModels />);
  await screen.findByText("Puste odpowiedzi");
  expect(screen.getAllByRole("table")[0].textContent).not.toContain("paused");
  fireEvent.click(screen.getByRole("button", { name: "Wznów" }));
  await waitFor(() => expect(axios.patch).toHaveBeenCalledWith("http://api.test/llm_models/2", { status: "active" },
    { headers: { "x-api-key": "test-key" } }));
  fireEvent.click(await screen.findByRole("button", { name: "Przywróć" }));
  await waitFor(() => expect(axios.patch).toHaveBeenCalledWith("http://api.test/llm_models/3", { status: "active" },
    { headers: { "x-api-key": "test-key" } }));
});

it("links a visible shared warning to the model page", async () => {
  show(<ModelCatalogWarning />);
  const link = await screen.findByRole("link", { name: "Sprawdź modele LLM" });
  expect(link.getAttribute("href")).toBe("/llm-models");
  expect(screen.getByRole("alert")).toBeTruthy();
});

it("does not show a shared warning for new models alone", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: { alerts: [{ kind: "new", provider: "cloudferro" }] } });
  show(<ModelCatalogWarning />);
  await waitFor(() => expect(axios.get).toHaveBeenCalled());
  expect(screen.queryByRole("alert")).toBeNull();
});

it("shows a failed request summary and the target URL", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  vi.mocked(axios.get).mockRejectedValue({ config: { method: "get", url: "http://api.test/llm_models/alerts" },
    response: { status: 503 } });
  show(<LlmModels />);
  expect((await screen.findByRole("alert")).textContent).toContain("Nie udało się odświeżyć modeli LLM");
  expect(screen.getByText(/GET http:\/\/api.test\/llm_models\/alerts/)).toBeTruthy();
  vi.restoreAllMocks();
});
